// dsi-jail: runs one untrusted command in a disposable Linux jail.
//
//   jail ROOT IMAGE BASE WORK WORK_MODE TMP_BYTES FSIZE NOFILE BPF CGROUPS CWD ENVC [ENV...] ARGV...
//
// ROOT       empty directory used as the mount point
// IMAGE      read-only root filesystem (contains proc dev tmp work base)
// BASE       read-only copy of the base revision, or "-"
// WORK       writable work directory, or "-"
// WORK_MODE  rw | ro
// BPF        file with the seccomp program (struct sock_filter[])
// CGROUPS    comma-separated cgroup.procs files to join before anything else
//
// Every step must succeed. A failure is reported on the status channel and nothing runs.
// The command never holds that channel, so it cannot forge a result.
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <linux/capability.h>
#include <linux/filter.h>
#include <linux/seccomp.h>
#include <linux/securebits.h>
#include <sched.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mount.h>
#include <sys/prctl.h>
#include <sys/resource.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <sys/syscall.h>
#include <sys/wait.h>
#include <unistd.h>
#include <grp.h>

#define STATUS_FD 3
#define FIRST_COMMAND_ID 65536
#define INIT_ID 65533
#define MAX_FILTER 1024

static struct sock_filter filter[MAX_FILTER];
static struct sock_fprog program = { 0, filter };

static void report(const char *kind, const char *what, int n) {
  char line[256];
  int len = snprintf(line, sizeof line, "%s %s %d\n", kind, what, n);
  if (len > 0 && write(STATUS_FD, line, (size_t)len) < 0) _exit(125);
}
static void die(const char *step) { report("setup-failed", step, errno); _exit(125); }
#define MUST(step, expr) do { if ((expr) < 0) die(step); } while (0)

static long long number(const char *s) {
  char *end; errno = 0;
  long long n = strtoll(s, &end, 10);
  if (errno || *end || end == s || n < 0) { errno = EINVAL; die("number"); }
  return n;
}
static const char *under(const char *root, const char *rel) {
  static char path[4096];
  int n = snprintf(path, sizeof path, "%s%s", root, rel);
  if (n < 0 || (size_t)n >= sizeof path) { errno = ENAMETOOLONG; die("path"); }
  return path;
}
// Not MS_REC: a mount below the source must not come along.
static void bind(const char *step, const char *from, const char *to, unsigned long flags) {
  MUST(step, mount(from, to, NULL, MS_BIND, NULL));
  MUST(step, mount(NULL, to, NULL, MS_BIND | MS_REMOUNT | flags, NULL));
}
static void limit(int what, rlim_t n) {
  struct rlimit r = { n, n };
  MUST("rlimit", setrlimit(what, &r));
}

// Drops to an unprivileged id with no capability and no way to regain one.
static void drop(int id) {
  for (int c = 0; c <= 63; c++) if (prctl(PR_CAPBSET_DROP, c, 0, 0, 0) < 0 && errno != EINVAL) die("bounding-set");
  MUST("ambient", prctl(PR_CAP_AMBIENT, PR_CAP_AMBIENT_CLEAR_ALL, 0, 0, 0));
  MUST("securebits", prctl(PR_SET_SECUREBITS, SECBIT_NOROOT | SECBIT_NOROOT_LOCKED | SECBIT_NO_SETUID_FIXUP_LOCKED | SECBIT_KEEP_CAPS_LOCKED | SECBIT_NO_CAP_AMBIENT_RAISE | SECBIT_NO_CAP_AMBIENT_RAISE_LOCKED, 0, 0, 0));
  MUST("groups", setgroups(0, NULL));
  MUST("gid", setresgid(id, id, id));
  MUST("uid", setresuid(id, id, id));
  struct __user_cap_header_struct h = { _LINUX_CAPABILITY_VERSION_3, 0 };
  struct __user_cap_data_struct d[2] = { { 0, 0, 0 }, { 0, 0, 0 } };
  MUST("capset", syscall(SYS_capset, &h, d));
  MUST("no-new-privs", prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0));
  MUST("seccomp", syscall(SYS_seccomp, SECCOMP_SET_MODE_FILTER, 0, &program));
  if (setuid(0) == 0) { errno = EPERM; die("regained-root"); }
}

int main(int argc, char **argv) {
  // The supervisor passes the status channel as standard input, so that no other descriptor has to be handed over. The
  // command gets /dev/null there.
  if (dup2(0, STATUS_FD) != STATUS_FD) _exit(125);
  close(0);
  if (open("/dev/null", O_RDONLY) != 0) die("stdin");
  if (argc < 15) { errno = EINVAL; die("usage"); }
  const char *root = argv[1], *image = argv[2], *base = argv[3], *work = argv[4], *cwd = argv[11];
  int work_ro = strcmp(argv[5], "rw") != 0;
  long long tmp_bytes = number(argv[6]), fsize = number(argv[7]), nofile = number(argv[8]), command_id = number(argv[12]), envc = number(argv[13]);
  if (command_id < FIRST_COMMAND_ID || command_id > 0x7ffffff0) { errno = EINVAL; die("command-id"); }
  if (envc > argc - 15) { errno = EINVAL; die("usage"); }
  char **command = argv + 14 + envc;

  // If the supervisor dies, so does everything here.
  pid_t supervisor = getppid();
  MUST("pdeathsig", prctl(PR_SET_PDEATHSIG, SIGKILL));
  if (getppid() != supervisor || supervisor == 1) { errno = ESRCH; die("supervisor-gone"); }
  MUST("close-fds", syscall(SYS_close_range, STATUS_FD + 1, ~0U, 0));
  MUST("status-fd", fcntl(STATUS_FD, F_SETFD, FD_CLOEXEC));

  // Join the cgroups first, so that no later process is outside them.
  for (char *p = strtok(argv[10], ","); p; p = strtok(NULL, ",")) {
    int fd = open(p, O_WRONLY | O_CLOEXEC); MUST("cgroup", fd);
    MUST("cgroup", write(fd, "0", 1)); close(fd);
  }
  int bpf = open(argv[9], O_RDONLY | O_CLOEXEC); MUST("seccomp-file", bpf);
  ssize_t got = read(bpf, filter, sizeof filter); close(bpf);
  if (got <= 0 || got == sizeof filter || got % (ssize_t)sizeof filter[0]) { errno = EINVAL; die("seccomp-file"); }
  program.len = (unsigned short)(got / (ssize_t)sizeof filter[0]);

  MUST("unshare", unshare(CLONE_NEWNS | CLONE_NEWNET | CLONE_NEWPID | CLONE_NEWIPC | CLONE_NEWUTS | CLONE_NEWCGROUP));
  pid_t init = fork(); MUST("fork", init);
  if (init) {
    int st;
    while (waitpid(init, &st, 0) < 0) if (errno != EINTR) _exit(125);
    if (WIFSIGNALED(st)) report("init-killed", "signal", WTERMSIG(st));
    _exit(WIFEXITED(st) ? WEXITSTATUS(st) : 125);
  }

  // PID 1 of the new namespace: when it ends the kernel kills everything in it.
  MUST("pdeathsig", prctl(PR_SET_PDEATHSIG, SIGKILL));
  MUST("private", mount(NULL, "/", NULL, MS_REC | MS_PRIVATE, NULL));
  bind("image", image, root, MS_RDONLY | MS_NOSUID | MS_NODEV);
  MUST("dev", mount("tmpfs", under(root, "/dev"), "tmpfs", MS_NOSUID | MS_NOEXEC, "size=64k,nr_inodes=16,mode=0755"));
  // Own nodes, not the host's: a lock, a watch or a new timestamp on a shared one would reach the host and other jobs.
  const struct { const char *path; unsigned minor; } devices[] = { { "/dev/null", 3 }, { "/dev/zero", 5 }, { "/dev/full", 7 }, { "/dev/random", 8 }, { "/dev/urandom", 9 } };
  mode_t mask = umask(0);
  for (size_t i = 0; i < sizeof devices / sizeof *devices; i++) MUST("device", mknod(under(root, devices[i].path), S_IFCHR | 0666, makedev(1, devices[i].minor)));
  umask(mask);
  MUST("dev", mount(NULL, under(root, "/dev"), NULL, MS_REMOUNT | MS_RDONLY | MS_NOSUID | MS_NOEXEC, NULL));
  char options[96];
  snprintf(options, sizeof options, "size=%lld,nr_inodes=4096,mode=1777", tmp_bytes);
  MUST("tmp", mount("tmpfs", under(root, "/tmp"), "tmpfs", MS_NOSUID | MS_NODEV | MS_NOEXEC, options));
  if (strcmp(base, "-")) bind("base", base, under(root, "/base"), MS_RDONLY | MS_NOSUID | MS_NODEV | MS_NOEXEC);
  if (strcmp(work, "-")) bind("work", work, under(root, "/work"), MS_NOSUID | MS_NODEV | (work_ro ? MS_RDONLY : 0));
  MUST("proc", mount("proc", under(root, "/proc"), "proc", MS_NOSUID | MS_NODEV | MS_NOEXEC, "subset=pid,hidepid=2"));
  // Swap the root and unmount the host's completely.
  MUST("pivot", chdir(root));
  MUST("pivot", syscall(SYS_pivot_root, ".", "."));
  MUST("pivot", umount2(".", MNT_DETACH));
  MUST("chdir", chdir("/"));
  MUST("chdir", chdir(cwd));
  MUST("hostname", sethostname("dsi-jail", 8));
  umask(022);
  // With a limit of 0 the kernel still starts a core_pattern helper, as root on the host. With 1 it does not.
  limit(RLIMIT_CORE, 1); limit(RLIMIT_MEMLOCK, 0); limit(RLIMIT_MSGQUEUE, 0);
  limit(RLIMIT_FSIZE, (rlim_t)fsize); limit(RLIMIT_NOFILE, (rlim_t)nofile);

  int gate[2]; MUST("gate", pipe2(gate, O_CLOEXEC));
  pid_t child = fork(); MUST("fork", child);
  if (!child) {
    char go; close(gate[1]);
    if (read(gate[0], &go, 1) != 1) _exit(125);
    MUST("setsid", setsid());
    drop((int)command_id);
    char *none[] = { NULL };
    char **env = envc ? argv + 14 : none;
    if (envc) { // terminate the environment list without touching argv[14 + envc]
      char **copy = calloc((size_t)envc + 1, sizeof *copy);
      if (!copy) die("env");
      memcpy(copy, argv + 14, (size_t)envc * sizeof *copy);
      env = copy;
    }
    execve(command[0], command, env);
    die("exec"); // fd 3 is close-on-exec, so it is still open here
  }
  // A different id from the command's, so that the command cannot signal it.
  drop(INIT_ID);
  MUST("pdeathsig", prctl(PR_SET_PDEATHSIG, SIGKILL)); // cleared by the id change
  close(0); close(1); close(2);
  report("ready", "-", 0);
  if (write(gate[1], "g", 1) != 1) _exit(125);
  close(gate[0]); close(gate[1]);
  for (;;) {
    int st; pid_t p = waitpid(-1, &st, 0);
    if (p < 0) { if (errno == EINTR) continue; _exit(125); }
    if (p != child) continue;
    if (WIFEXITED(st)) report("exit", "code", WEXITSTATUS(st)); else report("exit", "signal", WTERMSIG(st));
    _exit(0);
  }
}

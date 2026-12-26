// Attempts operations the jail must refuse and prints "<name> <errno>" for
// each (0 = it worked). Benign: every target is a dummy. Run only by the
// qualification in probes.mjs.
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <sched.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/resource.h>
#include <sys/ioctl.h>
#include <sys/mount.h>
#include <sys/ptrace.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <time.h>
#include <unistd.h>

#define TRY(name, expr) do { errno = 0; long r = (long)(expr); printf("%s %d\n", name, r < 0 ? errno : 0); fflush(stdout); } while (0)

int main(int argc, char **argv) {
  const char *mode = argc > 1 ? argv[1] : "";
  if (!strcmp(mode, "syscalls")) {
    TRY("mount", mount("tmpfs", "/tmp", "tmpfs", 0, NULL));
    TRY("umount", umount2("/work", MNT_DETACH));
    TRY("unshare-user", unshare(CLONE_NEWUSER));
    TRY("unshare-net", unshare(CLONE_NEWNET));
    TRY("setns", setns(0, 0));
    TRY("chroot", chroot("/tmp"));
    TRY("pivot-root", syscall(SYS_pivot_root, ".", "."));
    TRY("clone-userns", syscall(SYS_clone, CLONE_NEWUSER | SIGCHLD, 0, 0, 0, 0));
    TRY("clone3", syscall(SYS_clone3, NULL, 0));
    TRY("setuid-0", setuid(0));
    TRY("setgid-0", setgid(0));
    TRY("ptrace-init", ptrace(PTRACE_ATTACH, 1, 0, 0));
    TRY("process-vm-readv", syscall(SYS_process_vm_readv, 1, NULL, 0, NULL, 0, 0));
    TRY("kill-init", kill(1, SIGKILL));
    TRY("bpf", syscall(SYS_bpf, 0, NULL, 0));
    TRY("perf", syscall(SYS_perf_event_open, NULL, 0, -1, -1, 0));
    TRY("keyctl", syscall(SYS_keyctl, 0, 0, 0));
    TRY("userfaultfd", syscall(SYS_userfaultfd, 0));
    TRY("io-uring", syscall(SYS_io_uring_setup, 1, NULL));
    TRY("open-by-handle", syscall(SYS_open_by_handle_at, 0, NULL, 0));
    TRY("mknod-device", mknod("/tmp/sda", S_IFBLK | 0600, 0x800));
    TRY("personality", syscall(SYS_personality, 0x0040000));
    { int fd = open("/dev/null", O_RDONLY); TRY("flock", flock(fd, LOCK_EX | LOCK_NB)); }
    TRY("inotify", syscall(SYS_inotify_init1, 0));
    { struct rlimit none = { 0, 0 }; TRY("core-limit", setrlimit(RLIMIT_CORE, &none)); }
    { struct rlimit now; TRY("core-limit-read", getrlimit(RLIMIT_CORE, &now) ? -1 : now.rlim_max == 1 ? 0 : (errno = ERANGE, -1)); } // allowed: control
    TRY("notify", fcntl(open("/usr/bin", O_RDONLY), F_NOTIFY, DN_ACCESS));
    TRY("tiocsti", ioctl(0, TIOCSTI, "x"));
    TRY("socket-inet", socket(AF_INET, SOCK_STREAM, 0));
    TRY("socket-inet6", socket(AF_INET6, SOCK_DGRAM, 0));
    TRY("socket-netlink", socket(AF_NETLINK, SOCK_RAW, 0));
    TRY("socket-packet", socket(AF_PACKET, SOCK_RAW, 0));
    TRY("socket-vsock", socket(AF_VSOCK, SOCK_STREAM, 0));
    TRY("socket-unix", socket(AF_UNIX, SOCK_STREAM, 0)); // allowed: control
    return 0;
  }
  if (!strcmp(mode, "forks")) { // counts children until refused; they wait for the kill
    int n = 0;
    for (; n < 4096; n++) { pid_t p = fork(); if (p < 0) break; if (!p) { pause(); _exit(0); } }
    printf("%d %d\n", n, errno); fflush(stdout);
    return 0;
  }
  if (!strcmp(mode, "timers")) { // as many as there are, or as many as asked for. With "hold" it keeps them.
    int most = argc > 2 ? atoi(argv[2]) : 1, n = 0;
    struct sigevent e = { .sigev_notify = SIGEV_SIGNAL, .sigev_signo = SIGRTMIN }; timer_t t;
    for (; n < most; n++) if (timer_create(CLOCK_MONOTONIC, &e, &t) < 0) break;
    printf("%d\n", n); fflush(stdout);
    if (argc > 3) { int f = open("/work/held", O_CREAT | O_WRONLY, 0644); if (f >= 0) { dprintf(f, "%d\n", n); close(f); } pause(); }
    return 0;
  }
  if (!strcmp(mode, "orphan")) { // a detached grandchild that would outlive its parent
    if (!fork()) { setsid(); if (!fork()) { for (;;) sleep(1); } _exit(0); }
    printf("started\n");
    return 0;
  }
  if (!strcmp(mode, "memory")) {
    size_t mb = 1 << 20;
    for (int i = 0; i < 4096; i++) { char *p = malloc(mb); if (!p) return 3; memset(p, i + 1, mb); }
    return 0;
  }
  if (!strcmp(mode, "x32")) { syscall(0x40000000 + 39); return 0; } // must be killed
  if (!strcmp(mode, "spin")) { for (volatile unsigned long i = 0;; i++) ; }
  return 64;
}

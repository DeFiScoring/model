// Seccomp filter for the jail, generated as classic BPF.
//
// This is a deny list. It removes the system calls most used for kernel
// attacks and namespace escape and every socket family except AF_UNIX. An
// allow list would be stronger, but Node's set changes between releases.
// Calls newer than HIGHEST_KNOWN return ENOSYS, so a new kernel does not
// silently add surface.
import { sha256 } from '../lib/canonical.mjs';

const EPERM = 1; const ENOSYS = 38; const EACCES = 13;
const HIGHEST_KNOWN = 462;
// x86_64 numbers. Other architectures are refused by the host check.
export const DENIED = Object.freeze({
  ptrace: 101, syslog: 103, mknod: 133, personality: 135, modify_ldt: 154, pivot_root: 155, adjtimex: 159, chroot: 161, acct: 163,
  settimeofday: 164, mount: 165, umount2: 166, swapon: 167, swapoff: 168, reboot: 169, sethostname: 170, setdomainname: 171, iopl: 172,
  ioperm: 173, flock: 73, inotify_init: 253, inotify_init1: 294, init_module: 175, delete_module: 176, quotactl: 179, lookup_dcookie: 212, clock_settime: 227, mbind: 237, set_mempolicy: 238,
  kexec_load: 246, add_key: 248, request_key: 249, keyctl: 250, migrate_pages: 256, mknodat: 259, unshare: 272, move_pages: 279,
  perf_event_open: 298, fanotify_init: 300, name_to_handle_at: 303, open_by_handle_at: 304, clock_adjtime: 305, setns: 308,
  process_vm_readv: 310, process_vm_writev: 311, kcmp: 312, finit_module: 313, kexec_file_load: 320, bpf: 321, userfaultfd: 323,
  io_uring_setup: 425, io_uring_enter: 426, io_uring_register: 427, open_tree: 428, move_mount: 429, fsopen: 430, fsconfig: 431,
  fsmount: 432, fspick: 433, pidfd_getfd: 438, process_madvise: 440, mount_setattr: 442, quotactl_fd: 443, memfd_secret: 447,
});
const CLONE = 56; const CLONE3 = 435; const SOCKET = 41; const IOCTL = 16; const FCNTL = 72; const SETRLIMIT = 160; const PRLIMIT64 = 302; const RLIMIT_CORE = 4;
const NEW_NAMESPACES = 0x7e020000 >>> 0; // CLONE_NEW{NS,CGROUP,UTS,IPC,USER,PID,NET}

const LD = 0x20; const JEQ = 0x15; const JGT = 0x25; const JGE = 0x35; const JSET = 0x45; const RET = 0x06;
const KILL = 0x80000000; const ALLOW = 0x7fff0000; const errno = (n) => 0x00050000 | n;
const NR = 0; const ARCH = 4; const arg = (n) => 16 + 8 * n; // low half, little endian

export function buildFilter() {
  const p = [];
  const op = (code, k, jt = 0, jf = 0) => p.push([code, jt, jf, k >>> 0]);
  op(LD, ARCH); op(JEQ, 0xc000003e, 1, 0); op(RET, KILL);
  op(LD, NR);
  op(JGE, 0x40000000, 0, 1); op(RET, KILL); // x32 numbers would bypass the list
  op(JGT, HIGHEST_KNOWN, 0, 1); op(RET, errno(ENOSYS));
  for (const nr of Object.values(DENIED)) { op(JEQ, nr, 0, 1); op(RET, errno(EPERM)); }
  // clone3 passes its flags in memory, where a filter cannot read them. With
  // ENOSYS the C library falls back to clone.
  op(JEQ, CLONE3, 0, 1); op(RET, errno(ENOSYS));
  op(JEQ, CLONE, 0, 4); op(LD, arg(0)); op(JSET, NEW_NAMESPACES, 0, 1); op(RET, errno(EPERM)); op(RET, ALLOW);
  op(JEQ, SOCKET, 0, 4); op(LD, arg(0)); op(JEQ, 1, 1, 0); op(RET, errno(EACCES)); op(RET, ALLOW);
  op(JEQ, IOCTL, 0, 5); op(LD, arg(1)); op(JEQ, 0x5412, 1, 0); op(JEQ, 0x541c, 0, 1); op(RET, errno(EPERM)); op(RET, ALLOW);
  // F_NOTIFY watches a folder, and the image is the same for all jobs.
  op(JEQ, FCNTL, 0, 4); op(LD, arg(1)); op(JEQ, 1026, 0, 1); op(RET, errno(EPERM)); op(RET, ALLOW);
  // The jail sets the core limit to 1. A job that lowers it to 0 would bring the host's core helper back.
  op(JEQ, SETRLIMIT, 0, 4); op(LD, arg(0)); op(JEQ, RLIMIT_CORE, 0, 1); op(RET, errno(EPERM)); op(RET, ALLOW);
  op(JEQ, PRLIMIT64, 0, 8); op(LD, arg(1)); op(JEQ, RLIMIT_CORE, 0, 5); op(LD, arg(2)); op(JEQ, 0, 0, 2); op(LD, arg(2) + 4); op(JEQ, 0, 1, 0); op(RET, errno(EPERM)); op(RET, ALLOW);
  op(RET, ALLOW);
  const out = Buffer.alloc(p.length * 8);
  p.forEach(([code, jt, jf, k], i) => { out.writeUInt16LE(code, i * 8); out[i * 8 + 2] = jt; out[i * 8 + 3] = jf; out.writeUInt32LE(k, i * 8 + 4); });
  return out;
}
export const filterDigest = () => sha256(buildFilter());

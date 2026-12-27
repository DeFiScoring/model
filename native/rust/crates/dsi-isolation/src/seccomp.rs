//! Seccomp filter for the jail, generated as classic BPF.
//!
//! This is a deny list. It removes the system calls most used for kernel attacks and namespace escape and every socket
//! family except `AF_UNIX`. An allow list would be stronger, but the set that a language runtime needs changes between
//! releases. Calls newer than `HIGHEST_KNOWN` return `ENOSYS`, so a new kernel does not silently add surface.

const EPERM: u32 = 1;
const EACCES: u32 = 13;
const ENOSYS: u32 = 38;
const HIGHEST_KNOWN: u32 = 462;
/// Numbers of `x86_64`. Other architectures are refused by the host check.
pub const DENIED: [(&str, u32); 64] = [
    ("ptrace", 101),
    ("syslog", 103),
    ("mknod", 133),
    ("personality", 135),
    ("modify_ldt", 154),
    ("pivot_root", 155),
    ("adjtimex", 159),
    ("chroot", 161),
    ("acct", 163),
    ("settimeofday", 164),
    ("mount", 165),
    ("umount2", 166),
    ("swapon", 167),
    ("swapoff", 168),
    ("reboot", 169),
    ("sethostname", 170),
    ("setdomainname", 171),
    ("iopl", 172),
    ("ioperm", 173),
    ("flock", 73),
    ("inotify_init", 253),
    ("inotify_init1", 294),
    ("init_module", 175),
    ("delete_module", 176),
    ("quotactl", 179),
    ("lookup_dcookie", 212),
    ("clock_settime", 227),
    ("mbind", 237),
    ("set_mempolicy", 238),
    ("kexec_load", 246),
    ("add_key", 248),
    ("request_key", 249),
    ("keyctl", 250),
    ("migrate_pages", 256),
    ("mknodat", 259),
    ("unshare", 272),
    ("move_pages", 279),
    ("perf_event_open", 298),
    ("fanotify_init", 300),
    ("name_to_handle_at", 303),
    ("open_by_handle_at", 304),
    ("clock_adjtime", 305),
    ("setns", 308),
    ("process_vm_readv", 310),
    ("process_vm_writev", 311),
    ("kcmp", 312),
    ("finit_module", 313),
    ("kexec_file_load", 320),
    ("bpf", 321),
    ("userfaultfd", 323),
    ("io_uring_setup", 425),
    ("io_uring_enter", 426),
    ("io_uring_register", 427),
    ("open_tree", 428),
    ("move_mount", 429),
    ("fsopen", 430),
    ("fsconfig", 431),
    ("fsmount", 432),
    ("fspick", 433),
    ("pidfd_getfd", 438),
    ("process_madvise", 440),
    ("mount_setattr", 442),
    ("quotactl_fd", 443),
    ("memfd_secret", 447),
];

const CLONE: u32 = 56;
const CLONE3: u32 = 435;
const SOCKET: u32 = 41;
const IOCTL: u32 = 16;
const FCNTL: u32 = 72;
const SETRLIMIT: u32 = 160;
const PRLIMIT64: u32 = 302;
const RLIMIT_CORE: u32 = 4;
/// `CLONE_NEW{NS,CGROUP,UTS,IPC,USER,PID,NET}`.
const NEW_NAMESPACES: u32 = 0x7e02_0000;

const LD: u16 = 0x20;
const JEQ: u16 = 0x15;
const JGT: u16 = 0x25;
const JGE: u16 = 0x35;
const JSET: u16 = 0x45;
const RET: u16 = 0x06;
const KILL: u32 = 0x8000_0000;
const ALLOW: u32 = 0x7fff_0000;
const NR: u32 = 0;
const ARCH: u32 = 4;
const fn errno(n: u32) -> u32 {
    0x0005_0000 | n
}
/// The low half of an argument, little endian.
const fn arg(n: u32) -> u32 {
    16 + 8 * n
}

/// One instruction: code, steps to skip when true, steps to skip when false, operand.
pub type Op = (u16, u8, u8, u32);

/// The filter as a program.
pub fn program() -> Vec<Op> {
    let (allow, no) = ((RET, 0, 0, ALLOW), (RET, 0, 0, errno(EPERM)));
    let mut p = vec![
        (LD, 0, 0, ARCH),
        (JEQ, 1, 0, 0xc000_003e),
        (RET, 0, 0, KILL),
        (LD, 0, 0, NR),
        // x32 numbers would bypass the list.
        (JGE, 0, 1, 0x4000_0000),
        (RET, 0, 0, KILL),
        (JGT, 0, 1, HIGHEST_KNOWN),
        (RET, 0, 0, errno(ENOSYS)),
    ];
    for (_, nr) in DENIED {
        p.extend([(JEQ, 0, 1, nr), no]);
    }
    // clone3 passes its flags in memory, where a filter cannot read them. With ENOSYS the C library falls back to clone.
    p.extend([(JEQ, 0, 1, CLONE3), (RET, 0, 0, errno(ENOSYS))]);
    p.extend([(JEQ, 0, 4, CLONE), (LD, 0, 0, arg(0)), (JSET, 0, 1, NEW_NAMESPACES), no, allow]);
    p.extend([(JEQ, 0, 4, SOCKET), (LD, 0, 0, arg(0)), (JEQ, 1, 0, 1), (RET, 0, 0, errno(EACCES)), allow]);
    p.extend([(JEQ, 0, 5, IOCTL), (LD, 0, 0, arg(1)), (JEQ, 1, 0, 0x5412), (JEQ, 0, 1, 0x541c), no, allow]);
    // F_NOTIFY watches a folder, and the image is the same for all jobs.
    p.extend([(JEQ, 0, 4, FCNTL), (LD, 0, 0, arg(1)), (JEQ, 0, 1, 1026), no, allow]);
    // The jail sets the core limit to 1. A job that lowers it to 0 would bring the host's core helper back.
    p.extend([(JEQ, 0, 4, SETRLIMIT), (LD, 0, 0, arg(0)), (JEQ, 0, 1, RLIMIT_CORE), no, allow]);
    p.extend([(JEQ, 0, 8, PRLIMIT64), (LD, 0, 0, arg(1)), (JEQ, 0, 5, RLIMIT_CORE), (LD, 0, 0, arg(2)), (JEQ, 0, 2, 0)]);
    p.extend([(LD, 0, 0, arg(2) + 4), (JEQ, 1, 0, 0), no, allow, allow]);
    p
}
/// The program as the kernel reads it: `struct sock_filter[]`.
pub fn bytes(program: &[Op]) -> Vec<u8> {
    program.iter().flat_map(|&(code, jt, jf, k)| code.to_le_bytes().into_iter().chain([jt, jf]).chain(k.to_le_bytes())).collect()
}

#[cfg(test)]
mod tests {
    #[test]
    fn the_filter_has_the_bytes_of_the_reference() {
        // sha256 of buildFilter() in src/isolation/seccomp.mjs at the reference revision.
        assert_eq!(dsi_contracts::sha256(&super::bytes(&super::program())), "cdbd578762a3a7f5bc2c55002106f2a0ca1664acee41e840be5cc44ab03a4359");
    }
}

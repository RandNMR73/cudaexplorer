// The same items in another order: all 64 lanes of a wave take a long one, or none does. 1024 items.
#![no_std]
#![feature(abi_gpu_kernel, link_llvm_intrinsics)]
#![allow(internal_features)]

#[panic_handler]
fn panic(_: &core::panic::PanicInfo) -> ! {
    loop {}
}

unsafe extern "C" {
    #[link_name = "llvm.amdgcn.workitem.id.x"]
    fn local_id() -> u32;
    #[link_name = "llvm.amdgcn.workgroup.id.x"]
    fn group_id() -> u32;
}

fn steps(i: u32) -> u32 {
    if i % 16 == 0 { 400 } else { 10 }
}

#[unsafe(no_mangle)]
pub unsafe extern "gpu-kernel" fn uneven(out: *mut f32, x: *const f32) {
    let at = unsafe { local_id() + 64 * group_id() };
    let i = (at % 64) * 16 + at / 64;
    let start = unsafe { *x.add(i as usize) };
    let mut y = start;
    for _ in 0..steps(i) {
        y = y * 0.5 + start;
    }
    unsafe { *out.add(i as usize) = y };
}

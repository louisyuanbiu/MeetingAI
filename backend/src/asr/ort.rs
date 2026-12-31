//! Run the optional Pyannote segmentation graph with the very same CPU
//! ONNX Runtime used by sherpa. Only this graph needs direct access to ORT.
use super::native::Engine;
use anyhow::{bail, ensure, Result};
use std::{
    ffi::{c_char, c_void, CStr, CString},
    os::windows::ffi::OsStrExt,
    path::Path,
    ptr::null_mut,
    slice,
};

type Raw = *mut c_void;
type Out = *mut Raw;
type Name = *const c_char;
type Status = Raw;
type Release = unsafe extern "system" fn(Raw);
#[repr(C)]
struct Base {
    get_api: unsafe extern "system" fn(u32) -> *const Api,
}
// Stable prefix of OrtApi in ONNX Runtime v1.23.2 onnxruntime_c_api.h.
// Each unused slot is one function pointer. Keep the original order and
// explicit ranges; extension fields beyond ReleaseSessionOptions are unused.
#[repr(C)]
struct Api {
    unused_0_1: [usize; 2],
    message: unsafe extern "system" fn(Status) -> Name,
    env: unsafe extern "system" fn(i32, Name, Out) -> Status,
    unused_4_6: [usize; 3],
    session: unsafe extern "system" fn(Raw, *const u16, Raw, Out) -> Status,
    unused_8: usize,
    run: unsafe extern "system" fn(
        Raw,
        Raw,
        *const Name,
        *const Raw,
        usize,
        *const Name,
        usize,
        Out,
    ) -> Status,
    options: unsafe extern "system" fn(Out) -> Status,
    unused_11_23: [usize; 13],
    intra: unsafe extern "system" fn(Raw, i32) -> Status,
    inter: unsafe extern "system" fn(Raw, i32) -> Status,
    unused_26_36: [usize; 11],
    output_name: unsafe extern "system" fn(Raw, usize, Raw, *mut *mut c_char) -> Status,
    unused_38_48: [usize; 11],
    tensor: unsafe extern "system" fn(Raw, Raw, usize, *const i64, usize, i32, Out) -> Status,
    unused_50: usize,
    data: unsafe extern "system" fn(Raw, Out) -> Status,
    unused_52_59: [usize; 8],
    element_type: unsafe extern "system" fn(Raw, *mut i32) -> Status,
    rank: unsafe extern "system" fn(Raw, *mut usize) -> Status,
    dimensions: unsafe extern "system" fn(Raw, *mut i64, usize) -> Status,
    unused_63_64: [usize; 2],
    shape: unsafe extern "system" fn(Raw, Out) -> Status,
    unused_66_68: [usize; 3],
    cpu: unsafe extern "system" fn(i32, i32, Out) -> Status,
    unused_70_75: [usize; 6],
    free: unsafe extern "system" fn(Raw, Raw) -> Status,
    unused_77: usize,
    allocator: unsafe extern "system" fn(Out) -> Status,
    unused_79_91: [usize; 13],
    release_env: Release,
    release_status: Release,
    release_memory: Release,
    release_session: Release,
    release_value: Release,
    unused_97_98: [usize; 2],
    release_shape: Release,
    release_options: Release,
}
const _: () = {
    use std::mem::offset_of;
    assert!(offset_of!(Api, output_name) == 296);
    assert!(offset_of!(Api, shape) == 520);
    assert!(offset_of!(Api, allocator) == 624);
    assert!(offset_of!(Api, release_options) == 800);
};
struct Owned(Raw, Release);
impl Drop for Owned {
    fn drop(&mut self) {
        unsafe {
            (self.1)(self.0);
        }
    }
}
impl Api {
    fn check(&self, status: Status) -> Result<()> {
        if !status.is_null() {
            let _owner = Owned(status, self.release_status);
            let msg = unsafe { (self.message)(status) };
            ensure!(!msg.is_null(), "分段模型运行失败");
            bail!(
                "分段模型运行失败 · {}",
                unsafe { CStr::from_ptr(msg) }.to_string_lossy()
            );
        }
        Ok(())
    }
    fn owned(&self, release: Release, create: impl FnOnce(Out) -> Status) -> Result<Owned> {
        let mut p = null_mut();
        self.check(create(&mut p))?;
        ensure!(!p.is_null(), "分段模型返回空值");
        Ok(Owned(p, release))
    }
}

pub struct Segmentation<'a> {
    api: &'a Api,
    output: CString,
    session: Owned,
    cpu: Owned,
    _env: Owned,
}
impl<'a> Segmentation<'a> {
    pub fn new(engine: &'a Engine, file: &Path) -> Result<Self> {
        let wide: Vec<u16> = file.as_os_str().encode_wide().chain([0]).collect();
        // SAFETY: request the exact v23 table and keep it borrowed from the
        // engine. Release owned value/session handles before the environment.
        unsafe {
            let base = engine
                .ort
                .get::<unsafe extern "system" fn() -> *const Base>(b"OrtGetApiBase\0")?(
            );
            ensure!(!base.is_null(), "找不到 ONNX Runtime 接口");
            let api = ((*base).get_api)(23);
            ensure!(!api.is_null(), "不支持当前 ONNX Runtime 版本");
            let api = &*api;
            let env = api.owned(api.release_env, |p| (api.env)(3, c"MeetingAI".as_ptr(), p))?;
            let options = api.owned(api.release_options, |p| (api.options)(p))?;
            api.check((api.intra)(options.0, 1))?;
            api.check((api.inter)(options.0, 1))?;
            let session = api.owned(api.release_session, |p| {
                (api.session)(env.0, wide.as_ptr(), options.0, p)
            })?;
            let cpu = api.owned(api.release_memory, |p| (api.cpu)(1, 0, p))?;
            let mut allocator = null_mut();
            api.check((api.allocator)(&mut allocator))?;
            let mut name = null_mut();
            api.check((api.output_name)(session.0, 0, allocator, &mut name))?;
            ensure!(!name.is_null(), "缺少分段模型输出");
            let output = CStr::from_ptr(name).to_owned();
            api.check((api.free)(allocator, name.cast()))?;
            Ok(Self {
                api,
                output,
                session,
                cpu,
                _env: env,
            })
        }
    }

    pub fn labels(&self, samples: &[f32]) -> Result<Vec<usize>> {
        let a = self.api;
        let shape = [1, 1, samples.len() as i64];
        let mut data = samples.to_vec();
        let input_name = c"x".as_ptr();
        let output_name = self.output.as_ptr();
        // Input backing storage outlives the ORT tensor. Validate type, rank
        // and shape before reading the model's [1, frames, 7] output.
        unsafe {
            let input = a.owned(a.release_value, |p| {
                (a.tensor)(
                    self.cpu.0,
                    data.as_mut_ptr().cast(),
                    std::mem::size_of_val(samples),
                    shape.as_ptr(),
                    3,
                    1,
                    p,
                )
            })?;
            let output = a.owned(a.release_value, |p| {
                (a.run)(
                    self.session.0,
                    null_mut(),
                    &input_name,
                    &input.0,
                    1,
                    &output_name,
                    1,
                    p,
                )
            })?;
            let info = a.owned(a.release_shape, |p| (a.shape)(output.0, p))?;
            let mut kind = 0;
            let mut rank = 0;
            a.check((a.element_type)(info.0, &mut kind))?;
            a.check((a.rank)(info.0, &mut rank))?;
            ensure!(kind == 1 && rank == 3, "分段模型输出类型错误");
            let mut size = [0i64; 3];
            a.check((a.dimensions)(info.0, size.as_mut_ptr(), 3))?;
            ensure!(
                size[0] == 1 && (1..=4000).contains(&size[1]) && size[2] == 7,
                "分段模型输出形状错误"
            );
            let mut raw = null_mut();
            a.check((a.data)(output.0, &mut raw))?;
            ensure!(!raw.is_null(), "分段模型输出为空");
            let logits = slice::from_raw_parts(raw.cast::<f32>(), size[1] as usize * 7);
            Ok(logits
                .chunks_exact(7)
                .map(|row| (1..7).fold(0, |j, i| if row[i] > row[j] { i } else { j }))
                .collect())
        }
    }
}

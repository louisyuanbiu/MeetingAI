//! Narrow bindings to the Windows x64 sherpa-onnx 1.12.31 C API.
//! Config layout follows sherpa-onnx/c-api/c-api.h at that tag. Models use
//! relative ASCII paths since the native reader uses narrow fopen on Windows.
use super::RATE;
use anyhow::{ensure, Context, Result};
use libloading::Library;
use std::{
    ffi::{c_char, c_void, CStr},
    path::Path,
    slice,
};

type Ptr = *const c_void;
type Str = *const c_char;
type Destroy = unsafe extern "C" fn(Ptr);
pub const WINDOW: usize = 512;

#[derive(Default)]
#[repr(C)]
struct Whisper {
    encoder: Str,
    decoder: Str,
    language: Str,
    task: Str,
    tail_paddings: i32,
    token_timestamps: i32,
    segment_timestamps: i32,
}
#[derive(Default)]
#[repr(C)]
struct SenseVoice {
    model: Str,
    language: Str,
    use_itn: i32,
}
#[derive(Default)]
#[repr(C)]
struct Canary {
    models_and_languages: [Str; 4],
    use_pnc: i32,
}
#[derive(Default)]
#[repr(C)]
struct FunAsr {
    paths_and_prompts: [Str; 6],
    max_new_tokens: i32,
    temperature: f32,
    top_p: f32,
    seed: i32,
    language: Str,
    itn: i32,
    hotwords: Str,
}
#[derive(Default)]
#[repr(C)]
struct Model {
    transducer: [Str; 3],
    paraformer: Str,
    nemo_ctc: Str,
    whisper: Whisper,
    tdnn: Str,
    tokens: Str,
    threads: i32,
    debug: i32,
    provider: Str,
    model_type: Str,
    modeling_unit: Str,
    bpe_vocab: Str,
    telespeech_ctc: Str,
    sense: SenseVoice,
    moonshine: [Str; 5],
    fire_red: [Str; 2],
    dolphin: Str,
    zip_ctc: Str,
    canary: Canary,
    wenet: Str,
    omnilingual: Str,
    medasr: Str,
    fun_asr: FunAsr,
    fire_red_ctc: Str,
}
#[derive(Default)]
#[repr(C)]
struct Config {
    sample_rate: i32,
    feature_dim: i32,
    model: Model,
    lm: Str,
    scale: f32,
    method: Str,
    max_paths: i32,
    hotwords: Str,
    score: f32,
    fsts: Str,
    fars: Str,
    blank_penalty: f32,
    homophone_replacer: [Str; 3],
}
#[derive(Default)]
#[repr(C)]
struct Detector {
    model: Str,
    threshold: f32,
    min_silence: f32,
    min_speech: f32,
    window: i32,
    max_speech: f32,
}
#[repr(C)]
struct VadConfig {
    silero: Detector,
    rate: i32,
    threads: i32,
    provider: Str,
    debug: i32,
    ten: Detector,
}
#[repr(C)]
struct Speech {
    start: i32,
    data: *const f32,
    n: i32,
}
#[repr(C)]
struct EmbeddingConfig {
    model: Str,
    threads: i32,
    debug: i32,
    provider: Str,
}

// ABI values cross-checked with sizeof/offsetof in the upstream C header.
const _: () = {
    use std::mem::{offset_of, size_of};
    assert!(size_of::<Config>() == 512);
    assert!(size_of::<Model>() == 408);
    assert!(size_of::<VadConfig>() == 88);
    assert!(size_of::<EmbeddingConfig>() == 24);
    assert!(offset_of!(Model, sense) == 152);
    assert!(offset_of!(Model, tokens) == 96);
    assert!(offset_of!(Config, method) == 432);
};

// Handles borrow the engine so no DLL can be unloaded while a stream or
// model still owns any result. The sherpa library must unload before ORT.
macro_rules! native_api {
    ($($field:ident: $symbol:ident($($arg:ty),*) $(-> $ret:ty)?;)+) => {
        pub struct Engine {
            $($field: unsafe extern "C" fn($($arg),*) $(-> $ret)?,)+
            _sherpa: Library, pub(super) ort:Library,
        }
        impl Engine {
            pub fn load(root:&Path) -> Result<Self> {
                let dir=root.join("engine");
                ensure!(dir.is_absolute(), "语音引擎目录必须是绝对路径");
                // SAFETY: the two version-pinned engine DLLs are always loaded
                // by absolute path. Signatures match the header for this build.
                unsafe {
                    let ort=Library::new(dir.join("onnxruntime.dll")).context("未能加载 ONNX Runtime")?;
                    let lib=Library::new(dir.join("sherpa-onnx-c-api.dll")).context("未能加载语音引擎")?;
                    let version=lib.get::<unsafe extern "C" fn()->Str>(b"SherpaOnnxGetVersionStr\0")?();
                    ensure!(!version.is_null() && CStr::from_ptr(version).to_bytes()==b"1.12.31", "语音引擎版本不匹配");
                    Ok(Self {
                        $($field:*lib.get(concat!("SherpaOnnx",stringify!($symbol),"\0").as_bytes())?,)+
                        _sherpa:lib, ort,
                    })
                }
            }
        }
    };
}
native_api! {
    create:CreateOfflineRecognizer(*const Config)->Ptr;
    destroy:DestroyOfflineRecognizer(Ptr);
    stream:CreateOfflineStream(Ptr)->Ptr;
    drop_stream:DestroyOfflineStream(Ptr);
    accept:AcceptWaveformOffline(Ptr,i32,*const f32,i32);
    decode:DecodeOfflineStream(Ptr,Ptr);
    result:GetOfflineStreamResult(Ptr)->Ptr;
    drop_result:DestroyOfflineRecognizerResult(Ptr);
    vad:CreateVoiceActivityDetector(*const VadConfig,f32)->Ptr;
    drop_vad:DestroyVoiceActivityDetector(Ptr);
    feed:VoiceActivityDetectorAcceptWaveform(Ptr,*const f32,i32);
    empty:VoiceActivityDetectorEmpty(Ptr)->i32;
    front:VoiceActivityDetectorFront(Ptr)->Ptr;
    pop:VoiceActivityDetectorPop(Ptr);
    drop_speech:DestroySpeechSegment(Ptr);
    flush:VoiceActivityDetectorFlush(Ptr);
    extractor:CreateSpeakerEmbeddingExtractor(*const EmbeddingConfig)->Ptr;
    drop_extractor:DestroySpeakerEmbeddingExtractor(Ptr);
    dimension:SpeakerEmbeddingExtractorDim(Ptr)->i32;
    speaker_stream:SpeakerEmbeddingExtractorCreateStream(Ptr)->Ptr;
    speaker_accept:OnlineStreamAcceptWaveform(Ptr,i32,*const f32,i32);
    speaker_finish:OnlineStreamInputFinished(Ptr);
    drop_speaker_stream:DestroyOnlineStream(Ptr);
    ready:SpeakerEmbeddingExtractorIsReady(Ptr,Ptr)->i32;
    compute:SpeakerEmbeddingExtractorComputeEmbedding(Ptr,Ptr)->Ptr;
    drop_embedding:SpeakerEmbeddingExtractorDestroyEmbedding(Ptr);
}

struct Handle<'a> {
    engine: &'a Engine,
    ptr: Ptr,
    destroy: Destroy,
}
impl<'a> Handle<'a> {
    fn new(engine: &'a Engine, ptr: Ptr, destroy: Destroy) -> Result<Self> {
        ensure!(!ptr.is_null(), "语音引擎未能初始化模型或处理音频");
        Ok(Self {
            engine,
            ptr,
            destroy,
        })
    }
}
impl Drop for Handle<'_> {
    fn drop(&mut self) {
        unsafe { (self.destroy)(self.ptr) }
    }
}

pub struct Recognizer<'a>(Handle<'a>);
impl<'a> Recognizer<'a> {
    pub fn new(engine: &'a Engine, whisper: bool) -> Result<Self> {
        let mut config = Config {
            sample_rate: RATE as i32,
            feature_dim: 80,
            method: c"greedy_search".as_ptr(),
            max_paths: 4,
            ..Config::default()
        };
        let m = &mut config.model;
        m.provider = c"cpu".as_ptr();
        if whisper {
            m.threads = (std::thread::available_parallelism()
                .map(usize::from)
                .unwrap_or(2)
                / 2)
            .clamp(1, 4) as i32;
            m.whisper.encoder =
                c"models/sherpa-onnx-whisper-turbo/turbo-encoder.int8.onnx".as_ptr();
            m.whisper.decoder =
                c"models/sherpa-onnx-whisper-turbo/turbo-decoder.int8.onnx".as_ptr();
            m.whisper.language = c"".as_ptr();
            m.whisper.task = c"transcribe".as_ptr();
            m.whisper.tail_paddings = -1;
            m.tokens = c"models/sherpa-onnx-whisper-turbo/turbo-tokens.txt".as_ptr();
        } else {
            m.threads = 2;
            m.sense.model = c"models/model.int8.onnx".as_ptr();
            m.sense.language = c"auto".as_ptr();
            m.sense.use_itn = 1;
            m.tokens = c"models/tokens.txt".as_ptr();
        }
        let ptr = unsafe { (engine.create)(&config) };
        Ok(Self(Handle::new(engine, ptr, engine.destroy)?))
    }

    pub fn decode(&self, clip: &[f32], left_pad: usize) -> Result<String> {
        let mut pcm = vec![0.0; left_pad + clip.len() + RATE / 5];
        pcm[left_pad..left_pad + clip.len()].copy_from_slice(clip);
        let e = self.0.engine;
        unsafe {
            let stream = Handle::new(e, (e.stream)(self.0.ptr), e.drop_stream)?;
            (e.accept)(stream.ptr, RATE as i32, pcm.as_ptr(), pcm.len().try_into()?);
            (e.decode)(self.0.ptr, stream.ptr);
            let result = Handle::new(e, (e.result)(stream.ptr), e.drop_result)?;
            // OfflineRecognizerResult begins with a null-terminated text pointer.
            let text = *result.ptr.cast::<Str>();
            ensure!(!text.is_null(), "语音识别结果无效");
            Ok(CStr::from_ptr(text)
                .to_string_lossy()
                .split_whitespace()
                .collect::<Vec<_>>()
                .join(" "))
        }
    }
}

pub struct Vad<'a>(Handle<'a>);
impl<'a> Vad<'a> {
    pub fn new(e: &'a Engine) -> Result<Self> {
        let config = VadConfig {
            silero: Detector {
                model: c"models/silero_vad.onnx".as_ptr(),
                threshold: 0.45,
                min_silence: 0.5,
                min_speech: 0.17,
                window: WINDOW as i32,
                max_speech: 18.0,
            },
            rate: RATE as i32,
            threads: 1,
            provider: c"cpu".as_ptr(),
            debug: 0,
            ten: Detector::default(),
        };
        let ptr = unsafe { (e.vad)(&config, 60.0) };
        Ok(Self(Handle::new(e, ptr, e.drop_vad)?))
    }
    pub fn accept(&mut self, samples: &[f32]) {
        debug_assert_eq!(samples.len(), WINDOW);
        unsafe { (self.0.engine.feed)(self.0.ptr, samples.as_ptr(), samples.len() as i32) }
    }
    pub fn finish(&mut self) {
        unsafe { (self.0.engine.flush)(self.0.ptr) }
    }
    pub fn next(&mut self) -> Result<Option<(usize, Vec<f32>)>> {
        let e = self.0.engine;
        unsafe {
            if (e.empty)(self.0.ptr) != 0 {
                return Ok(None);
            }
            let speech = Handle::new(e, (e.front)(self.0.ptr), e.drop_speech)?;
            let seg = &*speech.ptr.cast::<Speech>();
            ensure!(
                seg.start >= 0 && !seg.data.is_null() && (1..=60 * RATE as i32).contains(&seg.n),
                "语音活动检测结果无效"
            );
            let samples = slice::from_raw_parts(seg.data, seg.n as usize).to_vec();
            (e.pop)(self.0.ptr);
            Ok(Some((seg.start as usize, samples)))
        }
    }
}

pub struct Speaker<'a>(Handle<'a>);
impl<'a> Speaker<'a> {
    pub fn new(e: &'a Engine) -> Result<Self> {
        let config = EmbeddingConfig {
            model: c"models/3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx".as_ptr(),
            threads: 1,
            debug: 0,
            provider: c"cpu".as_ptr(),
        };
        let ptr = unsafe { (e.extractor)(&config) };
        Ok(Self(Handle::new(e, ptr, e.drop_extractor)?))
    }
    pub fn vector(&self, clip: &[f32]) -> Result<Option<Vec<f32>>> {
        let e = self.0.engine;
        unsafe {
            let n = (e.dimension)(self.0.ptr);
            ensure!((1..=8192).contains(&n), "声纹维度无效");
            let stream = Handle::new(e, (e.speaker_stream)(self.0.ptr), e.drop_speaker_stream)?;
            (e.speaker_accept)(
                stream.ptr,
                RATE as i32,
                clip.as_ptr(),
                clip.len().try_into()?,
            );
            (e.speaker_finish)(stream.ptr);
            if (e.ready)(self.0.ptr, stream.ptr) == 0 {
                return Ok(None);
            }
            let data = Handle::new(e, (e.compute)(self.0.ptr, stream.ptr), e.drop_embedding)?;
            Ok(Some(
                slice::from_raw_parts(data.ptr.cast::<f32>(), n as usize).to_vec(),
            ))
        }
    }
}

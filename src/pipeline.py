"""Local capture and ASR. Online input scope is set independently for each session."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import msvcrt
import os
import subprocess
import sys
import tempfile
import time
import traceback

from transcribe import ASR_FILES, write
from session_layout import file_at, session_name, video_allowed, work_dir
from library_index import refresh as refresh_index
from summary_agents import MODE_MAP, NAMES


ROOT = Path(__file__).resolve().parents[1]
CREATE = subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS
NO_ASR = object()


def record_only(session, follow):
    """Wait for the recorder to commit its final tracks before exporting them."""
    write(session / 'asr.txt', '正在录音 · 未安装语音转写模型' if follow else '未安装语音转写模型')
    last = time.monotonic()
    index = 0
    while follow and not (session / 'STOP').is_file():
        # As in transcribe._transcribe, an interrupted recorder must not keep
        # the session lock forever. A normal capture commits every 30 seconds.
        if (session / 'audio' / f'{index:06d}.ready').is_file():
            index += 1
            last = time.monotonic()
            continue
        if time.monotonic() - last > 240:
            return 1
        time.sleep(.4)
    write(session / 'asr.txt', '未安装语音转写模型 · 录音已保存在本机')
    return NO_ASR


def run_worker(name, session, *args):
    if name == 'transcribe.py' and not all((ROOT / 'models' / f).is_file() for f in ASR_FILES):
        return record_only(session, '--follow' in args)
    script = ROOT / 'src' / name
    cmd = [sys.executable, '-I', '-X', 'utf8', str(script), str(session), *args]
    with (session / 'worker.log').open('ab') as log:
        result = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=log,
                                stderr=log, cwd=ROOT, creationflags=CREATE)
    return result.returncode


def read(folder, name):
    path = folder / name
    return path.read_text(encoding='utf-8-sig').strip() if path.is_file() else ''


def visual_requested(folder):
    mode = read(folder, "summary-mode.txt")
    if not (folder / "STOP").is_file():
        return False
    if mode in MODE_MAP:
        import learning
        if not mode.endswith("-visual"):
            return False
        audio = learning.read(folder / "audio-mode.txt")
        return (audio in ("zoom", "teams", "tencent", "feishu", "device", "room")
                and video_allowed(folder, audio))
    return mode == "visual" and video_allowed(folder, legacy=True)


def prepare_frames(folder):
    if not visual_requested(folder):
        return [], ''
    if not file_at(folder, '会议录像.mp4').is_file():
        return [], '本场没有可用的录屏，已跳过画面分析。'
    write(folder / 'state.txt', 'frames')
    try:
        from keyframes import extract
        frames = extract(folder)
        if frames:
            return frames, ''
        return [], '没有提取到清晰稳定的画面，本次仅整理发言。'
    except Exception:
        return [], '无法从本次录像提取截图，已跳过画面分析。'


def summarize(folder, learning_frames=None):
    # Pre-upgrade sessions and unfinished recordings never opt in implicitly.
    warning = ''
    mode = read(folder, 'summary-mode.txt')
    if mode in MODE_MAP:
        raise ValueError("请通过本场已确认的助手整理任务生成纪要。")
    write(folder / 'visual-count.txt', '0')
    write(folder / 'visual-warning.txt', '')
    if mode in ('codex', 'visual') and (folder / 'STOP').is_file():
        import online
        try:
            frames, note = prepare_frames(folder)
            write(folder / 'state.txt', 'minutes')
            write(folder / 'visual-warning.txt', note)
            data = None
            if frames:
                try:
                    data = online.generate(folder, frames)
                except online.Unavailable as exc:
                    if any(k in str(exc) for k in ('登录不可用', '额度', '超时', '未找到')):
                        raise
                    write(folder / 'visual-warning.txt', '画面分析未完成，已改用逐字稿整理。')
                except Exception:
                    write(folder / 'visual-warning.txt', '图文引用未能通过核对，已改用逐字稿整理。')
                if data is not None and not data.get("visuals"):
                    write(folder / 'visual-warning.txt', '已检查候选截图，没有选出适合嵌入的共享画面。')
            if data is None:
                data = online.generate(folder)
            if data is not None:
                # Only the current, accepted shared visuals. A fallback or an
                # old manifest never authorizes an extra image read.
                if learning_frames is not None and frames and data.get("visuals"):
                    kept = {v["id"] for v in data["visuals"]}
                    learning_frames.extend(frame for frame in frames if frame["id"] in kept)
                write(folder / 'visual-count.txt', str(len(data.get('visuals', []))))
                write(folder / 'summary-warning.txt', '')
                return 'codex', data
        except online.Unavailable as exc:
            warning = str(exc)
        except Exception:
            warning = '在线整理未完成。'
    if warning:
        warning += ' 本次已改用本机整理。'
        if mode == 'visual':
            write(folder / 'visual-warning.txt', '本机整理只使用逐字稿，不含画面分析。')
    write(folder / 'summary-warning.txt', warning)
    write(folder / 'minutes.txt', '正在整理 · ' + ('在线服务不可用，转本机整理' if warning else '本机模型整理'))
    result = run_worker('minutes.py', folder)
    if result == 0:
        return 'local', None
    if result == 2 and not read(folder, 'minutes.txt').startswith('保留原纪要'):
        return 'extract', None
    return None, None


def export_media(folder):
    try:
        from media import assemble
        assemble(folder)
    except Exception:
        write(folder / 'media-warning.txt', '媒体合成未完成，请检查原始录音和磁盘空间。')


VOICE_MODES = ("audio", "combined")


def finish_recording(folder):
    """Keep the original media for a future explicit re-transcription."""
    import learning
    from report import render_recording

    # Never leave an unused one-shot upload grant for a future retry.
    for name in ('AUTO_AGENT', 'AUTO_AUDIO'):
        if learning.regular(folder / name):
            (folder / name).unlink()
    # Transcript-only Codex modes use the mode file itself as consent. A
    # later ASR retry must not inherit an unfulfilled online request.
    mode = read(folder, 'summary-mode.txt')
    if mode in ('codex', 'visual') or mode in MODE_MAP:
        write(folder / 'summary-mode.txt', 'local')
    write(folder / 'state.txt', 'media')
    export_media(folder)
    if not (file_at(folder, '会议纪要.html').exists() or (folder / '会议纪要.md').exists()):
        render_recording(folder)
        write(folder / 'summary-source.txt', 'recorded')
        write(folder / 'minutes.txt', '录音已保存 · 安装语音转写模型后可重新整理')
    write(folder / 'state.txt', 'recorded')
    refresh_index(folder, ROOT)
    return 0


def show_report(folder):
    """Open the native meeting reader. Never delegate an HTML file to Windows."""
    import learning
    if not learning.in_library(folder, ROOT) or not learning.regular(file_at(folder,'会议纪要.html')):
        raise OSError("无效的会议目录")
    subprocess.Popen([str(ROOT / 'bin' / 'MeetingAI.exe'), '--report', session_name(folder)],
                     cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)


def finish_agent(folder, mode, asr_ok, follow, open_final):
    """Finish a single authorized transcript request under this session's worker lock."""
    import learning
    import online
    import relisten_publish
    import report

    agent = MODE_MAP[mode]
    label = NAMES[agent]

    def wait(reason):
        detail = reason if reason.startswith(label) else f'{label} · {reason}'
        write(folder / 'minutes.txt', f'{detail} 已保留本场文件，请手动重试。')
        write(folder / 'state.txt', 'agent_waiting')
        return 1

    marker = folder / 'AUTO_AGENT'
    if not learning.in_library(folder, ROOT) or not learning.regular(folder / 'STOP'):
        return wait("未确认本场已结束，未发送会议内容。")
    try:
        # STOP also exists on interrupted and recovered recordings. The
        # recorder writes a separate single-use grant for this exact scope.
        granted = learning.read(marker)
        if learning.regular(marker):
            marker.unlink()
        write(folder / 'state.txt', 'media')
        export_media(folder)
        if (granted != mode or learning.read(folder / 'summary-mode.txt') != mode
                or (follow and (folder / 'warning.txt').exists())):
            return wait("未确认本次整理方式，未发送会议内容。")
        if not asr_ok or not learning.regular(file_at(folder, 'transcript.md')):
            return wait("本机转写未完成，未发送会议内容。")
        if visual_requested(folder) and not learning.regular(file_at(folder, '会议录像.mp4')):
            frames, note = [], "本场没有可用的录屏，已跳过画面分析。"
        else:
            frames, note = prepare_frames(folder)
        if (not learning.regular(folder / 'STOP') or learning.read(folder / 'summary-mode.txt') != mode
                or (follow and (folder / 'warning.txt').exists()) or (frames and not visual_requested(folder))):
            return wait("整理范围已变化，未发送会议内容。")
        write(folder / 'state.txt', 'minutes')
        write(folder / 'minutes.txt', f'正在整理 · {label}')
        # No retry through another provider, including when vision fails.
        # Publish the staged document and its metadata as one edition.
        with tempfile.TemporaryDirectory(dir=folder, prefix=".agent-", ignore_cleanup_errors=True) as tmp:
            stage = Path(tmp)
            data = online.generate(folder, frames or None, output_dir=stage, agent=agent)
            if data is None:
                return wait("本场没有可供整理的发言或画面。")
            selected = {v["id"] for v in data.get("visuals", [])}
            kept = [frame for frame in frames if frame["id"] in selected]
            if len(kept) != len(selected):
                raise ValueError("unknown visual evidence")
            if frames and not selected:
                note = "已检查候选截图，没有选出适合嵌入的共享画面。"
            kind = "图文整理" if selected else "文字整理"
            done = f"纪要完成 · {label} {kind}"
            for name, value in {
                "visual-count.txt": str(len(selected)), "visual-warning.txt": note,
                "summary-source.txt": agent, "summary-warning.txt": "",
                "minutes.txt": done, "state.txt": "done",
            }.items():
                write(stage / name, value)
            write(folder / "state.txt", "html")
            try:
                learned = learning.finish(folder, kept, root=ROOT)
            except Exception:
                learned = {"status": "unavailable"}
            report.render(folder, data, agent, learning=learned, output_dir=stage)
            for name in relisten_publish.FILES:
                path = stage / name
                if not learning.regular(path) or (not name.endswith("-warning.txt") and not path.stat().st_size):
                    raise ValueError("incomplete edition")
            prior_status = {
                "state.txt": "fallback" if learning.read(folder / "summary-source.txt") == "extract" else "done",
                "minutes.txt": "已恢复上一版纪要",
            }
            relisten_publish._commit(folder, stage, prior_status=prior_status)
    except online.Unavailable as exc:
        return wait(str(exc))
    except Exception:
        return wait("整理未完成，请检查助手配置、返回结果和本地文件。")
    refresh_index(folder, ROOT)
    if open_final:
        try:
            show_report(folder)
        except (OSError, NotImplementedError):
            write(folder / 'minutes.txt', done + '。未能自动打开，请从“全部记录”查看纪要。')
    return 0


def finish_audio(folder, asr_ok, open_final, live=None):
    """Finish a live recording under its existing worker lock. Never open a draft."""
    import learning
    import relisten

    def status(message):
        write(folder / relisten.STATUS, message)

    def fail(message):
        write(folder / 'state.txt', 'audio_failed')
        status(message + ' 已保留录音，请在“全部记录”中按时间选择本场，检查原音后重试整理。')
        return 1

    def manual(message):
        write(folder / 'state.txt', 'audio_waiting')
        write(folder / 'live-status.txt', message)
        write(folder / 'live-state.txt', 'manual')
        status('已保存录音 · 等待手动整理。' + message)
        return 1

    marker = folder / 'AUTO_AUDIO'
    learning_frames = []
    try:
        # STOP is also used by recovery and local reprocessing. Only an explicit
        # normal stop by this recording's owner supplies the one-shot marker.
        with ThreadPoolExecutor(max_workers=1) as pool:
            media = pool.submit(export_media, folder)
            mode = learning.read(folder / 'summary-mode.txt')
            if (not learning.in_library(folder, ROOT) or not learning.regular(folder / 'STOP')
                    or not learning.regular(marker) or (folder / 'warning.txt').exists()
                    or mode not in VOICE_MODES
                    or (mode == 'combined' and learning.read(marker) != 'combined')):
                return fail('未确认本场正常结束，未继续发送原音。' if live is not None else
                            '未确认本场正常结束，未发送原音。')
            marker.unlink()
            if (folder/'live-mode.txt').exists() and (live is None or live.manual or not live.exe):
                return manual("联网后请点击“开始整理”。")
            write(folder / 'state.txt', 'audio')
            done = relisten.generate_locked(folder, status, media.result,
                                            combined=mode == 'combined', learning_frames=learning_frames, live=live)
    except relisten.Unavailable as exc:
        if live is not None:
            return manual(str(exc))
        return fail(str(exc))
    except Exception:
        return fail('原音整理未完成，请检查本机程序、录音文件和磁盘空间。')
    else:
        # The HTML is committed. A meeting with hundreds of pages can take
        # some time to OCR for the vocabulary, so show the report first.
        if not asr_ok:
            done += '，本机逐字稿未完成'
        refresh_index(folder,ROOT)
        if open_final:
            try:
                show_report(folder)
            except (OSError, NotImplementedError):
                done += '。未能自动打开，请在“全部记录”中选择本场查看纪要。'
        try:
            if live is not None:
                live.status("done", done)
            status(done)
        except OSError:
            pass  # The transaction already committed the HTML and "done" state.
        return 0
    finally:
        if asr_ok:
            try:
                learning.finish(folder, learning_frames, root=ROOT)
            except Exception:
                pass  # Local vocabulary maintenance must never block the report.


def process(folder, follow, open_final=False, live_requested=False):
    folder = work_dir(folder)

    def state(value):
        write(folder / 'state.txt', value)

    # This session may have been opened from History while still running.
    with (folder / 'worker.lock').open('a+b') as guard:
        guard.seek(0)
        try:
            msvcrt.locking(guard.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return 3
        try:
            requested = read(folder, 'summary-mode.txt')
            if (requested in MODE_MAP and (folder / 'STOP').is_file()
                    and not (folder / 'AUTO_AGENT').exists()):
                previous = read(folder, 'state.txt')
                if previous in ('done', 'agent_waiting'):
                    return 0 if previous == 'done' else 1
            if (follow and (folder / 'STOP').is_file() and read(folder, 'summary-mode.txt') in VOICE_MODES
                    and not (folder / 'AUTO_AUDIO').exists()):
                # A delayed duplicate worker cannot relaunch a finished report,
                # discard a precise failure message, or consume another request.
                previous = read(folder, 'state.txt')
                if previous in ('done', 'audio_failed', 'audio_waiting'):
                    return 0 if previous == 'done' else 1
            state('asr')
            live = None
            with ThreadPoolExecutor(max_workers=1) as pool:
                task = None
                if (live_requested and follow and requested in VOICE_MODES
                        and (folder/'live-mode.txt').is_file()):
                    import live_meeting
                    live = live_meeting.LiveSession(folder, ROOT)
                    task = pool.submit(live.run)
                try:
                    result = run_worker('transcribe.py', folder, *(['--follow'] if follow else []))
                except OSError:
                    if requested not in MODE_MAP and (not follow or read(folder, 'summary-mode.txt') not in VOICE_MODES):
                        raise
                    result = 1
                if task is not None:
                    try:
                        task.result()
                    except Exception:
                        live.hold("实时整理中断。录音保存在本机，请手动整理。")
            if result is NO_ASR:
                # Only an explicitly selected original-audio mode can proceed
                # without a transcript. finish_audio validates its one-shot grant.
                if follow and requested in VOICE_MODES and read(folder, 'summary-mode.txt') == requested:
                    return finish_audio(folder, False, open_final, live)
                return finish_recording(folder)
            if requested in MODE_MAP:
                return finish_agent(folder, requested, result == 0, follow, open_final)
            if follow and not (folder / 'STOP').exists():
                # Recorder is still active or the window closed abnormally.
                # Do not mux a live file or send a partial meeting to the model.
                state('asr_failed')
                return 1
            if follow and read(folder, 'summary-mode.txt') in VOICE_MODES:
                # The online input does not depend on the local transcription.
                return finish_audio(folder, result == 0, open_final, live)
            if result:
                export_media(folder)
                state('asr_failed')
                return 1
            # Unload the ASR runtime before starting the LLM. Queue multiple meetings
            # per installation rather than competing for RAM during inference.
            state('queue')
            with ThreadPoolExecutor(max_workers=1) as pool:
                media = pool.submit(export_media, folder)
                # Never read the encoder's staging file or a previous frame set.
                if visual_requested(folder):
                    state('media')
                    media.result()
                    state('queue')
                with (ROOT / 'models' / 'summarizer.lock').open('a+b') as gate:
                    gate.seek(0)
                    for _ in range(7200):
                        try:
                            msvcrt.locking(gate.fileno(), msvcrt.LK_NBLCK, 1)
                            break
                        except OSError:
                            time.sleep(1)
                    else:
                        raise TimeoutError('等待上一个会议整理超时')
                    state('minutes')
                    learning_frames = []
                    mode, data = summarize(folder, learning_frames)
                if not media.done():
                    state('media')
                media.result()
            if not mode:
                state('minutes_failed')
                return 1
            state('html')
            from report import render
            summary = None
            try:
                import learning
                summary = learning.finish(folder, learning_frames)
            except Exception:
                # Never fail a recording or discard a summary over glossary IO.
                summary = {"status":"unavailable"}
            if summary is not None:
                render(folder, data, mode, learning=summary)
            else:
                render(folder, data, mode)
            write(folder / 'summary-source.txt', mode)
            if mode == 'codex':
                label = '图文整理' if data.get('visuals') else '文字整理'
                write(folder / 'minutes.txt', '纪要完成 · Codex ' + label)
            else:
                for stale in ('summary-model.txt', 'summary.json'):
                    (folder / stale).unlink(missing_ok=True)
            state('fallback' if mode == 'extract' else 'done')
            refresh_index(folder,ROOT)
            return 2 if mode == 'extract' else 0
        except Exception:
            with (folder / 'worker.log').open('a', encoding='utf-8') as log:
                traceback.print_exc(file=log)
            state('failed')
            return 1


if __name__ == '__main__':
    sys.exit(process(Path(sys.argv[1]).absolute(), '--follow' in sys.argv[2:],
                     '--open-final' in sys.argv[2:], '--live' in sys.argv[2:]))

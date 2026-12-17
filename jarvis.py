import ctypes
import inspect
import base64
import json
import logging
import math
import os
from pathlib import Path
import queue
import re
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk, simpledialog
import urllib.error
import urllib.parse
import webbrowser
from collections import deque

from jarvis_version import VERSION
import jarvis_updater
from jarvis_core import SPEECH_MODELS, SPEECH_MODEL_REPOS, speech_model_candidates, speech_decode_options, NEURAL_VOICES, NEURAL_QUALITY, NEURAL_PACKAGE, VOICE_PRESETS, dialogue_control, flexible_builtin, intent_worth_checking, intent_candidate, wake_command, classify, local_ai, normalize, speech_mode, speech_segment_usable, chrome_voice_intent, correct_app, extra_command, AI_MODELS, selected_ai_model, installed_ai_models, pull_ai_model, PREFERENCE_OPTIONS, PREFERENCE_LABELS, read_preferences, write_preferences, preference_command
from jarvis_features import CITIES, weather_request, weather, app_request, open_app, launch_app, app_status, installed_apps, blocked, match_app, ALIASES, reference_request, reference_lookup, REFERENCE_TOPICS

BASE = Path(__file__).resolve().parent
CONFIG = BASE / 'settings.json'
PREFERENCES = BASE / 'preferences.json'
NEURAL_PYTHON = BASE / 'neural-voice-env' / 'Scripts' / 'python.exe'
NEURAL_READY = BASE / 'neural-voice-env' / 'atlas-ready-1.3.1'
logging.basicConfig(filename=BASE / 'jarvis-error.log', encoding='utf-8', level=logging.INFO,
                    format='%(asctime)s %(levelname)s %(message)s')


def config():
    try:
        return json.loads(CONFIG.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def save_config(**kwargs):
    c = config(); c.update(kwargs)
    tmp = CONFIG.with_suffix('.tmp')
    tmp.write_text(json.dumps(c, ensure_ascii=False, indent=2), encoding='utf-8')
    tmp.replace(CONFIG)


def set_startup(enable):
    # A visible, user-removable shortcut, no registry edits or admin access.
    import win32com.client
    folder = Path(os.environ['APPDATA']) / 'Microsoft/Windows/Start Menu/Programs/Startup'
    link = folder / 'ATLAS Voice Assistant.lnk'
    if not enable:
        link.unlink(missing_ok=True)
        return
    folder.mkdir(parents=True, exist_ok=True)
    shell = win32com.client.Dispatch('WScript.Shell')
    shortcut = shell.CreateShortcut(str(link))
    shortcut.TargetPath = str(Path(sys.executable).with_name('pythonw.exe'))
    shortcut.Arguments = f'"{BASE / "jarvis.py"}" --minimized'
    shortcut.WorkingDirectory = str(BASE)
    shortcut.Description = 'ATLAS local voice assistant'
    shortcut.Save()


class Assistant:
    def __init__(self, events):
        self.events = events
        self.stop = threading.Event()
        self.paused = threading.Event()
        self.manual = threading.Event()
        self.typed = queue.Queue()
        self.reset_mic = threading.Event()
        self.engine = None
        self.korean_voice = False
        self.voice_choices = {}
        self.neural_process = None
        self.neural_responses = None
        self.neural_failed = False
        self.dialogue_turn = False
        self.conversation_active = False
        self.last_app = None
        self.history = []
        self.history_reset = threading.Event()
        self.model = None
        self.speech_device = 'cpu'
        self.speech_model_name = None
        self.noise_estimate = {}
        self.vad_model = None
        self.wake_model = None
        self.wake_model_name = None
        self.last_capture_stats = ''
        self.timer = None
        self.timer_deadline = None
        self.np = self.sd = None

    def emit(self, kind, text):
        self.events.put((kind, text))

    def init_voice(self):
        try:
            import pyttsx3
            self.engine = pyttsx3.init('sapi5')
            for voice in self.engine.getProperty('voices'):
                meta = (str(voice.id) + str(voice.name) + str(voice.languages)).lower()
                if any(x in meta for x in ('korean', 'heami', 'ko-kr', 'ko_kr', '한국어', '0412')):
                    self.voice_choices[str(voice.id)]=str(voice.name)
            self.korean_voice=bool(self.voice_choices)
            self.emit('voice_catalog',list(self.voice_choices.items()))
        except Exception:
            logging.exception('TTS initialization failed')
        if not self.korean_voice:
            self.emit('notice','한국어 Windows 음성이 없습니다. 설정의 진단 탭에서 답변을 확인할 수 있습니다.')

    def close_neural_voice(self):
        process=self.neural_process
        self.neural_process=None
        if process is not None:
            try: process.terminate()
            except OSError: pass

    def neural_response(self, timeout):
        deadline=time.monotonic()+timeout
        while not self.stop.is_set() and time.monotonic()<deadline:
            try:
                line=self.neural_responses.get(timeout=.2)
                if not line: raise OSError('Neural voice process closed')
                return line
            except queue.Empty: pass
        raise TimeoutError('Neural voice timed out')

    def speak_neural(self, spoken, c):
        import winsound
        if not NEURAL_READY.is_file() or not NEURAL_PYTHON.is_file():
            raise OSError('Neural voice not prepared')
        if self.neural_process is None or self.neural_process.poll() is not None:
            process=subprocess.Popen([str(NEURAL_PYTHON),'-u',str(BASE/'jarvis_core.py'),'--neural-voice-worker'],
                stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                encoding='utf-8',errors='replace',bufsize=1,cwd=BASE,env={**os.environ,'HF_HUB_OFFLINE':'1','PYTHONIOENCODING':'utf-8'},
                creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            self.neural_process=process
            responses=queue.Queue()
            self.neural_responses=responses
            def reader():
                try:
                    for line in process.stdout:
                        responses.put(line.strip())
                finally: responses.put('')
            threading.Thread(target=reader,daemon=True).start()
            if self.neural_response(45)!='READY': raise OSError('Neural voice initialization failed')
        if self.stop.is_set(): return
        synth_started=time.monotonic()
        request=json.dumps({'text':spoken,'voice':c.get('neural_voice','M1'),'rate':c.get('voice_rate','자연스럽게'),'quality':c.get('neural_quality','고음질')},ensure_ascii=True)
        self.neural_process.stdin.write(request+'\n')
        self.neural_process.stdin.flush()
        result=json.loads(self.neural_response(35))
        audio=base64.b64decode(result['wav'],validate=True)
        if len(audio)>24*1024*1024 or not audio.startswith(b'RIFF'):raise ValueError('Invalid neural audio')
        if not self.stop.is_set():
            self.emit('tts_latency',f'음성 합성: {time.monotonic()-synth_started:.2f}초')
            self.emit('state','말하는 중')
            winsound.PlaySound(audio,winsound.SND_MEMORY)

    def say(self, text):
        self.emit('answer', text)
        self.emit('state', '말하는 중')
        if self.stop.is_set():
            return
        try:
            c=config()
            spoken=re.sub(r'[*#`_]', '', text)[:650]
            spoken=re.sub(r'\s+',' ',spoken).strip()
            for pattern,word in ((r'\bGoogle Chrome\b','구글 크롬'),(r'\bVALORANT\b','발로란트'),(r'\bLeague of Legends\b','리그 오브 레전드'),(r'\bA Dance of Fire and Ice\b','얼불춤'),(r'\bDiscord\b','디스코드'),(r'\bATLAS\b','아틀라스')):
                spoken=re.sub(pattern,word,spoken,flags=re.I)
            if c.get('voice_backend')=='neural' and not self.neural_failed:
                try:
                    self.emit('state','음성 합성 중')
                    self.speak_neural(spoken,c)
                    self.emit('voice_backend','Supertonic 3 · '+c.get('neural_voice','M1')+' · '+c.get('neural_quality','고음질'))
                    return
                except Exception:
                    self.close_neural_voice()
                    self.neural_failed=True
                    logging.exception('Neural voice unavailable; using Windows voice')
                    self.emit('voice_backend','신경망 실패 · Windows 대체 출력')
                    self.emit('notice','신경망 음성 실패: Windows 음성으로 전환했습니다. 목소리 설정에서 재시도할 수 있습니다.')
                    self.emit('state','말하는 중 · 기본 음성')
            if self.engine is not None and self.korean_voice:
                if not self.neural_failed:
                    self.emit('voice_backend','Windows · 기본 음성')
                voice=c.get('voice_id')
                if voice not in self.voice_choices: voice=next(iter(self.voice_choices))
                self.engine.setProperty('voice',voice)
                self.engine.setProperty('rate',{'차분하게':150,'자연스럽게':165,'빠르게':185}.get(c.get('voice_rate'),165))
                self.engine.setProperty('volume',.92)
                self.engine.say(spoken)
                self.engine.runAndWait()
            else:
                self.emit('voice_backend','한국어 음성 미사용')
                import winsound
                winsound.MessageBeep()
        except Exception:
            logging.exception('TTS playback failed')
            self.emit('notice','음성 출력 오류: 설정의 진단 탭에서 답변을 확인하세요.')

    def request_app(self, app):
        self.last_app=app
        self.emit('state','앱 확인 중')
        try:
            status,name,choices=launch_app(app)
        except (OSError,ValueError):
            status,name,choices='failed',app,[]
        self.emit('app_result',(status,name))
        if status=='running':
            self.say(f'네. {name}이 실행 중입니다.')
        elif status=='requested':
            self.say(f'{name} 실행 요청을 보냈어요. 아직 실행 완료는 확인되지 않았습니다. 실행 확인이라고 말씀하시면 다시 확인할게요.')
        elif status=='missing':
            if choices: self.emit('app_suggestions',choices)
            self.say(f'{name}을 찾지 못했어요. 앱 이름을 다시 말씀해 주세요. 설정의 앱 목록에서도 찾을 수 있습니다.')
        elif status=='blocked':
            self.say('시스템 관리 도구는 실행하지 않습니다.')
        else:
            self.say(f'{name} 실행 요청에 실패했습니다. 다시 실행해 달라고 말하면 재시도하겠습니다.')

    def capture(self, timeout=None, standby=False, ready=False):
        """Record one phrase using local energy gating; release mic before inference/TTS."""
        sd, np = self.sd, self.np
        audio = queue.Queue(maxsize=40)
        c = config()
        index = c.get('mic_device')
        try:
            device = sd.query_devices(index, kind='input')
        except Exception:
            index = None
            device = sd.query_devices(kind='input')
        rate = 16000
        try:
            sd.check_input_settings(device=index, channels=1, dtype='int16', samplerate=rate)
        except Exception:
            rate = int(device['default_samplerate'])
        block = int(rate * .1)
        pre = deque(maxlen=7)
        frames = []
        silence = 0
        noise_key = (index,rate)
        noise = self.noise_estimate.get(noise_key,25.0)
        ambient = deque(maxlen=12)
        voiced = 0
        last_voice = None
        mode = speech_mode(c.get('speech_mode', 'balanced'))
        sensitivity = float(c.get('sensitivity', 3))
        floor = {1:100, 2:55, 3:30}.get(sensitivity,65)
        multiplier = {1:3.0, 2:2.2, 3:1.6}.get(sensitivity,2.2)
        start = time.monotonic()
        vad_audio = deque(maxlen=6)
        vad_tick=0
        vad_prob=None
        voice_gate=bool(c.get('voice_gate',True)) and self.vad_model is not None
        ready_tone=False
        def callback(indata, frame_count, timing, status):
            if ready_tone: return
            try:
                audio.put_nowait(bytes(indata))
            except queue.Full:
                pass
        with sd.RawInputStream(device=index, samplerate=rate, blocksize=block, channels=1,
                               dtype='int16', callback=callback):
            self._mic_error_shown = False
            if ready:
                # The microphone is already open when the ready tone sounds.
                self.emit('state','듣는 중 · 지금 말씀해 주세요')
                try:
                    import winsound
                    ready_tone=True
                    winsound.Beep(880,55)
                except Exception:
                    pass
                finally:
                    ready_tone=False
                start=time.monotonic()
            while not self.stop.is_set() and not self.paused.is_set():
                if (self.timer_deadline is not None and time.monotonic() >= self.timer_deadline) or not self.typed.empty() or self.reset_mic.is_set() or (standby and self.manual.is_set()):
                    return None
                if timeout is not None and time.monotonic() - start > timeout and not frames:
                    return None
                try:
                    raw = audio.get(timeout=.2)
                except queue.Empty:
                    continue
                samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32)
                samples -= samples.mean()
                rms = float(np.sqrt(np.mean(samples * samples)))
                self.emit('level', min(100, round(rms / 20)))
                threshold = max(floor, noise * multiplier)
                # Hysteresis: quiet syllables within an utterance should not
                # end it prematurely. Calibrate only from non-speech samples.
                active = rms >= (threshold * .65 if frames else threshold)
                if voice_gate:
                    # Local Silero speech probability over a short rolling window.
                    # Retain energy-only behavior on unsupported library versions.
                    vad_audio.append(samples/32768.0)
                    vad_tick+=1
                    if vad_tick%2==0 and len(vad_audio)>=3:
                        try:
                            clip=np.concatenate(tuple(vad_audio)).astype(np.float32)
                            if rate!=16000:
                                clip=np.interp(np.arange(round(len(clip)*16000/rate))*rate/16000,np.arange(len(clip)),clip).astype(np.float32)
                            clip=np.pad(clip,(0,(-len(clip))%512))
                            probs=np.asarray(self.vad_model(clip)).reshape(-1)
                            if len(probs): vad_prob=float(np.max(probs[-6:]))
                        except Exception:
                            logging.exception('Local voice gate unavailable; using energy detector')
                            self.vad_model=None;voice_gate=False;vad_prob=None
                    if vad_prob is not None:
                        if frames:
                            active=(active and vad_prob>=.12) or (rms>=floor*.5 and vad_prob>=.55)
                        else:
                            active=(active and vad_prob>=.20) or (rms>=floor*.5 and vad_prob>=.65)
                if not frames and not active:
                    ambient.append(rms)
                    if len(ambient) >= 6:
                        baseline = float(np.percentile(list(ambient),20))
                        noise = .85 * noise + .15 * min(baseline, floor*4)
                        self.noise_estimate[noise_key] = noise
                if not frames:
                    if active:
                        frames.extend(pre)
                        frames.append(raw)
                        voiced = 1
                        last_voice = time.monotonic()
                    else:
                        pre.append(raw)
                        noise = noise * .95 + rms * .05
                        self.noise_estimate[noise_key] = noise
                else:
                    frames.append(raw)
                    silence = 0 if active else silence + 1
                    if active:
                        voiced += 1
                        last_voice = time.monotonic()
                    if silence >= (mode['wake_silence'] if standby else mode['command_silence']) or len(frames) >= (80 if standby else 180):
                        if voiced < 2:
                            frames.clear(); pre.clear(); silence = 0; voiced = 0; last_voice = None
                            continue
                        break
        if not frames or self.stop.is_set() or self.paused.is_set() or (standby and self.manual.is_set()):
            return None
        # Keep a short trailing margin without decoding the whole pause.
        trim = max(0, silence - 3)
        if trim and len(frames) > trim:
            frames = frames[:-trim]
        self.last_voice = last_voice
        wave = np.frombuffer(b''.join(frames), dtype=np.int16).astype(np.float32) / 32768.0
        if rate != 16000:
            wave = np.interp(np.arange(round(len(wave) * 16000 / rate)) * rate / 16000,
                             np.arange(len(wave)), wave).astype(np.float32)
        if wave.size:
            wave -= wave.mean()
            # Mild gain for quiet inputs; avoid clipping or aggressive noise amplification.
            peak = float(np.max(np.abs(wave)))
            if .005 <= peak < .35:
                wave *= min(3.0, .35 / peak)
        self.last_capture_stats=f'녹음 {len(wave)/16000:.2f}초 · {rate}Hz · '+('음성 감지' if voice_gate else '신호 감지')
        return wave

    def load_speech_model(self, allow_gpu=False, gpu_failed=False):
        # Only use the already installed local models. No driver installation or
        # external requests, and a GPU failure must not stop CPU voice operation.
        threads = max(1, min(8, (os.cpu_count() or 2)//2))
        chosen = config().get('speech_model','small')
        chosen = chosen if chosen in SPEECH_MODELS else 'small'
        candidates = speech_model_candidates(chosen,gpu_failed)
        source=SPEECH_MODEL_REPOS.get(chosen,chosen)
        self.model = None
        if allow_gpu:
            try:
                import ctranslate2
                if ctranslate2.get_cuda_device_count() > 0:
                    supported = ctranslate2.get_supported_compute_types('cuda')
                    compute = next((x for x in ('int8_float16','float16','int8_float32') if x in supported),None)
                    if compute:
                        self.model = self.whisper_factory(source,device='cuda',compute_type=compute,
                            download_root=str(BASE/'models'),local_files_only=True,cpu_threads=threads)
                        # The actual decoder can fail even if initialization succeeded.
                        # A short synthetic input checks runtime library availability.
                        segments, _ = self.model.transcribe(self.np.zeros(16000,dtype=self.np.float32),
                            language='ko',beam_size=1,without_timestamps=True,temperature=0.0)
                        list(segments)
                        self.speech_device = 'cuda'
                        self.speech_model_name = chosen
                        self.emit('speech_backend',f'Whisper {chosen} · GPU')
                        return
            except Exception:
                logging.exception('GPU speech initialization failed; falling back')
            self.model = None
            candidates=speech_model_candidates(chosen,gpu_failed=True)
            self.emit('notice','GPU 가속을 사용할 수 없어 CPU 음성 인식을 사용합니다. 실제 모델은 음성 설정에서 확인하세요.')
        for name in candidates:
            try:
                self.model = self.whisper_factory(SPEECH_MODEL_REPOS.get(name,name),device='cpu',compute_type='int8',
                    download_root=str(BASE/'models'),local_files_only=True,cpu_threads=threads)
                # Validate and warm up on the chosen backend before listening.
                segments,_=self.model.transcribe(self.np.zeros(16000,dtype=self.np.float32),language='ko',beam_size=1,without_timestamps=True,temperature=0.0)
                list(segments)
                self.speech_device = 'cpu'
                self.speech_model_name = name
                self.emit('speech_backend',f'Whisper {name} · CPU')
                if name != chosen: self.emit('notice',f'{chosen} 모델이 준비되지 않아 {name} 모델을 사용합니다.')
                return
            except Exception:
                logging.exception('CPU speech model %s unavailable',name)
        raise RuntimeError('No local speech model available')

    def transcribe(self, wave, standby=False, confirmation=False):
        if wave is None:
            return ''
        mode = speech_mode(config().get('speech_mode', 'balanced'))
        started = time.monotonic()
        self.emit('state','음성 인식 중')
        decoder=self.wake_model if standby and self.wake_model is not None else self.model
        try:
            supports_hotwords='hotwords' in inspect.signature(decoder.transcribe).parameters
        except (TypeError,ValueError):
            supports_hotwords=False
        options=speech_decode_options(mode,standby,confirmation,self.conversation_active,
            supports_hotwords and bool(config().get('app_hotwords',True)),len(wave))
        def decode(opts):
            segments, _ = decoder.transcribe(wave, **opts)
            return list(segments)
        try:
            segments = decode(options)
        except Exception:
            if decoder is self.wake_model:
                self.wake_model=None
                decoder=self.model
                segments=decode(options)
            elif self.speech_device != 'cuda':
                raise
            else:
                logging.exception('GPU decode failed; falling back to CPU')
                self.load_speech_model(allow_gpu=False, gpu_failed=True)
                decoder=self.model
                segments=decode(options)

        result = ' '.join(seg.text.strip() for seg in segments
                          if speech_segment_usable(seg.no_speech_prob, seg.avg_logprob, mode)).strip()
        # If the fast wake model decoded the wake word plus an instruction,
        # use the full command model once for the same clip, with no forced wake.
        if standby and decoder is self.wake_model and wake_command(result) and not self.stop.is_set() and not self.paused.is_set():
            decoder=self.model
            full=decode(dict(options,beam_size=mode['command_beam']))
            refined=' '.join(seg.text.strip() for seg in full
                if speech_segment_usable(seg.no_speech_prob,seg.avg_logprob,mode)).strip()
            if wake_command(refined):
                result=refined
            else:
                # The command portion was not confirmed by the stronger model.
                # Ask for a fresh command instead of executing the weaker guess.
                result='아틀라스'
        # No redundant retry for "그럼": it will need explicit confirmation
        # regardless of the alternative, so a second pass only adds latency.
        if not result and not standby and not confirmation and mode['command_beam']<5 and len(wave)>=4800 and not self.stop.is_set() and not self.paused.is_set():
            if any(seg.no_speech_prob < .65 for seg in segments):
                alternate=decode(dict(options,beam_size=5,vad_filter=False))
                result=' '.join(seg.text.strip() for seg in alternate
                    if speech_segment_usable(seg.no_speech_prob,seg.avg_logprob,mode)).strip()
        done = time.monotonic()
        last = getattr(self,'last_voice',None)
        endpoint = max(0,started-last) if last is not None else 0
        self.emit('wake_stats' if standby else 'speech_stats', f'{"호출" if standby else "명령"} · 말 끝 대기 {endpoint:.2f}초 / 변환 {done-started:.2f}초 · '+self.last_capture_stats)
        return result

    def execute(self, text, voice=False, interpreted=False):
        self.dialogue_turn=False
        if voice:
            remainder=wake_command(text)
            if remainder is not None:
                text=remainder
            if not text.strip(): return
        text=flexible_builtin(text) or text
        k = normalize(text)
        control=dialogue_control(text)
        if control=='start':
            if not config().get('ai_enabled',False):
                self.say('AI 대화 기능이 꺼져 있어요. 설정에서 먼저 AI 대화를 켜 주세요.')
                self.emit('ai_setup_needed','')
                return
            try:
                model=selected_ai_model(config().get('ai_model','gemma3:1b'))
                if model not in installed_ai_models(): raise ValueError('Model missing')
            except (OSError,ValueError,KeyError,TypeError):
                self.say('대화 모델을 연결하지 못했어요. AI 대화 설정에서 연결을 확인해 주세요.')
                self.emit('ai_setup_needed','')
                return
            self.conversation_active=True
            self.dialogue_turn=True
            self.say('네, 말씀해 주세요. 대화를 끝내려면 대화 종료라고 말하면 돼요.')
            return
        if control=='end':
            self.conversation_active=False
            self.say('알겠습니다. 대기할게요.')
            return
        if control=='pause':
            self.conversation_active=False
            self.paused.set()
            self.say('마이크를 껐어요.')
            return
        if voice and not self.conversation_active:
            chrome=chrome_voice_intent(text)
            if chrome=='confirm':
                if not self.korean_voice and not (config().get('voice_backend')=='neural' and NEURAL_READY.is_file() and not self.neural_failed):
                    self.emit('chrome_confirm','')
                    self.emit('answer','크롬을 열라는 말인가요? 화면에서 확인해 주세요.')
                    return
                self.say('크롬을 열까요? 네 또는 아니요라고 말씀해 주세요.')
                if self.stop.is_set() or self.paused.is_set() or self.reset_mic.is_set() or not self.typed.empty():return
                self.emit('state','듣는 중 · 실행 확인')
                reply=self.transcribe(self.capture(timeout=5,ready=True),confirmation=True)
                if self.stop.is_set() or self.paused.is_set() or self.reset_mic.is_set() or not self.typed.empty():return
                if normalize(reply) in ('네','예','응','맞아','맞아요','열어줘','크롬열어줘'):
                    self.request_app('크롬')
                else:
                    self.say('실행하지 않았습니다.')
                return
            if chrome=='open':
                text='크롬 열어 줘'
                k=normalize(text)
        self.emit('reference_source','')
        if k in ('목소리테스트','음성테스트','목소리들려줘'):
            self.say('안녕하세요. 아틀라스입니다. 어떤 일을 도와드릴까요?')
            return
        if k in ('앱목록','앱목록보여줘','설치된앱보여줘','프로그램목록','실행가능한앱'):
            self.emit('app_picker',[])
            self.say('설치된 앱 목록을 화면에서 확인할 수 있습니다.')
            return
        if k in ('다시실행','다시실행해줘','다시켜줘','앱다시실행','앱다시실행해줘','다시해줘','그거다시켜줘','그앱다시열어줘','방금그앱다시실행해줘'):
            if self.last_app:
                self.request_app(self.last_app)
            else: self.say('다시 실행할 앱 이름을 먼저 알려 주세요.')
            return
        if k in ('실행확인','실행확인해줘','다시확인','다시확인해줘','앱실행확인','켜졌어','실행됐어'):
            if not self.last_app:
                self.say('어떤 앱인지 먼저 알려 주세요.')
                return
            result=app_status(self.last_app)
            self.emit('app_result',('running' if result is True else 'unverified',self.last_app))
            self.say('실행 중인 프로세스를 확인했습니다.' if result is True else '실행 완료를 확인하지 못했습니다. 앱이 아직 시작 중이거나 확인을 지원하지 않는 앱일 수 있습니다.')
            return
        if self.history_reset.is_set():
            self.history.clear()
            self.history_reset.clear()
        if k in ('대화기억지워줘','대화기록지워줘','대화초기화','대화초기화해줘'):
            self.history.clear()
            self.say('이번 실행의 대화 맥락을 초기화했습니다.')
            return
        memory = preference_command(text)
        if memory is not None:
            kind, value = memory
            prefs = read_preferences(PREFERENCES)
            if kind == 'show':
                summary = ', '.join(PREFERENCE_LABELS[key]+': '+val for key,val in prefs.items())
                self.say('저장된 설정은 '+summary+'입니다.' if summary else '아직 저장된 개인 설정이 없습니다.')
                return
            if kind == 'timer':
                duration = prefs.get('timer')
                if not duration:
                    self.say('기본 공부 타이머가 없습니다. 기억 관리에서 시간을 선택해 주세요.')
                    self.emit('memory_manage','')
                    return
                text = duration+' 타이머 설정해 줘'
                k = normalize(text)
            elif kind == 'unsupported':
                self.say('기억 기능은 관심 과목, 설명 방식, 공부 타이머 설정만 저장합니다. 다른 개인정보나 대화는 저장하지 않습니다.')
                return
            else:
                self.emit('memory_'+kind, value)
                self.say('화면에서 내용을 확인하고 승인해 주세요.')
                return
        if k in ('인터넷검색도움말','온라인검색도움말','검색가능한주제','백과사전주제'):
            self.emit('reference_help','')
            self.say('학습 주제의 온라인 백과사전을 조회할 수 있습니다. 예를 들어 광합성 검색해서 알려 줘라고 말해 보세요.')
            return
        topic = reference_request(text)
        if topic is not None:
            if not topic:
                self.say('현재 온라인 답변은 지원되는 학습 주제만 조회합니다. 메뉴의 온라인 학습 검색 도움말에서 목록을 확인해 주세요.')
                return
            self.emit('state','온라인 학습 자료 조회 중')
            try:
                excerpt, source = reference_lookup(topic)
                if not self.stop.is_set():
                    self.emit('reference_source',source)
                    self.say(excerpt+' 출처는 한국어 위키백과입니다.')
            except (OSError,ValueError,KeyError,TypeError,IndexError):
                self.say('온라인 자료를 확인하지 못했습니다. 인터넷 연결을 확인하거나 다른 학습 주제로 요청해 주세요.')
            return
        extra = extra_command(text)
        if extra is not None:
            kind, value = extra
            if kind == 'search':
                site, query = value
                # Explicit searches only, using fixed HTTPS destinations.
                base = {'google':'https://www.google.com/search?q=', 'naver':'https://search.naver.com/search.naver?query=', 'youtube':'https://www.youtube.com/results?search_query='}[site]
                ok = webbrowser.open(base + urllib.parse.quote_plus(query))
                self.say('검색 결과를 브라우저에 열었습니다.' if ok else '브라우저를 열지 못했습니다.')
            elif kind == 'volume':
                try:
                    # One small adjustment per explicit request.
                    key = 0xAF if value == 'up' else 0xAE
                    ctypes.windll.user32.keybd_event(key, 0, 0, 0)
                    ctypes.windll.user32.keybd_event(key, 0, 2, 0)
                    self.say('음량을 조절했습니다.')
                except Exception:
                    self.say('음량을 조절하지 못했습니다.')
            elif kind == 'mute_prompt':
                self.say('음소거 상태를 정확히 확인할 수 없어 Windows 음량 메뉴에서 설정해 주세요.')
            elif kind == 'timer':
                if self.timer is not None:
                    self.say('이미 타이머가 있습니다. 먼저 타이머 취소라고 말해 주세요.')
                    return
                self.timer_deadline = time.monotonic() + value
                self.timer = True
                self.say(f'{value}초 타이머를 시작했습니다.')
            elif kind == 'timer_cancel':
                self.timer = None
                self.timer_deadline = None
                self.say('타이머를 취소했습니다.')
            elif kind == 'timer_help':
                self.say('몇 분으로 설정할까요? 예를 들어 30분 타이머 설정해 줘라고 말씀해 주세요.')
            elif kind == 'timer_invalid':
                self.say('타이머는 1초부터 24시간까지 설정할 수 있습니다.')
            return
        if k in ('업데이트','업데이트해줘','업데이트확인','업데이트확인해줘','최신버전확인','새버전확인해줘','아틀라스업데이트해줘'):
            self.say('업데이트를 확인하겠습니다. 설치 전 화면에서 확인해 주세요.')
            self.emit('update_check', '')
            return
        req = weather_request(text, config().get('city','부산'))
        if req is not None:
            self.emit('state','날씨 조회 중')
            try: self.say(weather(*req))
            except (OSError, ValueError, KeyError, TypeError, IndexError):
                self.say('날씨 정보를 불러오지 못했습니다. 인터넷 연결을 확인하고 다시 요청해 주세요.')
            return
        if k in ('뭘할수있어','무엇을할수있어','도움말','기능알려줘','기능'):
            self.say('날씨와 날짜, 시간을 안내하고, 시작 메뉴에 등록된 앱을 이름으로 실행할 수 있습니다. 예를 들어 카카오톡 열어 줘, 내일 날씨 알려 줘라고 말해 보세요.')
            return
        action, value = classify(text)
        app = app_request(text)
        if app:
            app = correct_app(app)
        elif voice and not self.conversation_active and (k in ALIASES or any(k in names for names in ALIASES.values())):
            app = correct_app(k)
        if app:
            web_alias = {'유튜브':'youtube','youtube':'youtube','구글':'google','google':'google','네이버':'naver','naver':'naver','계산기':'calculator','메모장':'notepad','인터넷':'browser','브라우저':'browser'}
            if app in web_alias: action = web_alias[app]
        known_target=bool(app and (app in ALIASES or app in web_alias))
        if app and not known_target and not blocked(app):
            try:
                known_target=match_app(app,installed_apps()) is not None
            except (OSError,ValueError):
                pass
        c=config()
        if (not interpreted and action=='ai' and not known_target and not self.conversation_active
                and not (app and blocked(app)) and c.get('ai_enabled',False)
                and c.get('flexible_intents',True) and intent_worth_checking(text)):
            self.emit('state','명령 의미 확인 중')
            try:
                proposal=intent_candidate(text,selected_ai_model(c.get('ai_model','gemma3:1b')))
            except (OSError,ValueError,KeyError,TypeError):
                proposal=None
            if self.stop.is_set() or (voice and (self.paused.is_set() or self.reset_mic.is_set() or not self.typed.empty())):
                return
            if proposal:
                # All model-inferred actions require a separate affirmative
                # confirmation. The model cannot supply executable arguments.
                self.emit('intent_confirm',proposal)
                self.say(proposal+'라는 뜻인가요? 화면에서 확인해 주세요.')
                return
        if self.conversation_active and app and not known_target and not blocked(app):
            app=None
        if app and action not in ('youtube','google','naver','calculator','notepad','sleep','pause') and app not in ('인터넷','브라우저'):
            self.request_app(app)
            return
        if action == 'say':
            self.dialogue_turn=bool(config().get('ai_enabled',False))
            self.say(value)
        elif action == 'sleep':
            self.say('다시 대기하겠습니다.')
        elif action == 'pause':
            self.paused.set()
            self.say('마이크를 일시 정지했습니다. 화면에서 다시 켤 수 있습니다.')
        elif action in ('youtube', 'google', 'naver', 'browser'):
            url = {'youtube':'https://www.youtube.com/', 'google':'https://www.google.com/',
                   'naver':'https://www.naver.com/', 'browser':'https://www.google.com/'}[action]
            result = webbrowser.open(url)
            self.say('브라우저에 열기 요청을 보냈습니다.' if result else '브라우저를 열지 못했습니다.')
        elif action in ('calculator','notepad'):
            exe = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32' / ('calc.exe' if action == 'calculator' else 'notepad.exe')
            try:
                subprocess.Popen([str(exe)], shell=False)
                self.say('프로그램을 실행했습니다.')
            except OSError:
                self.say('프로그램을 실행하지 못했습니다.')
        else:
            c = config()
            if not c.get('ai_enabled', False):
                self.say('일반 대화는 아직 연결되지 않았어요. 설정에서 AI 대화를 켜 주세요.')
                self.emit('ai_setup_needed','')
                return
            model = selected_ai_model(c.get('ai_model', 'gemma3:1b'))
            self.emit('state', '생각하는 중')
            try:
                if model not in installed_ai_models():
                    self.say('선택한 AI 모델이 아직 준비되지 않았어요. AI 대화 설정에서 모델을 준비해 주세요.')
                    self.emit('ai_setup_needed','')
                    return
                ai_started=time.monotonic()
                reply = local_ai(value, model, self.history, read_preferences(PREFERENCES))
                self.emit('ai_latency',f'AI 답변 생성: {time.monotonic()-ai_started:.2f}초 · {model}')
                if not self.stop.is_set() and config().get('ai_enabled', False) and not self.history_reset.is_set():
                    self.dialogue_turn=True
                    self.say(reply)
                else:
                    self.history.clear()
            except (OSError, ValueError, KeyError, TypeError):
                self.conversation_active=False
                self.emit('ai_setup_needed','')
                self.say('AI 모델에 연결하지 못했어요. 설정에서 연결 상태를 확인해 주세요.')

    def run(self):
        try:
            self.emit('state', '음성 모델 준비 중')
            import numpy as np
            import sounddevice as sd
            from faster_whisper import WhisperModel
            self.np, self.sd = np, sd
            self.whisper_factory = WhisperModel
            self.load_speech_model(allow_gpu=config().get('speech_acceleration','cpu') == 'auto')
            try:
                from faster_whisper.vad import get_vad_model
                self.vad_model=get_vad_model()
                probe=self.np.asarray(self.vad_model(self.np.zeros(4096,dtype=self.np.float32)))
                if not probe.size: self.vad_model=None
            except Exception:
                self.vad_model=None
                logging.warning('Voice gate unavailable; using energy detector')
            if config().get('fast_wake',False) and self.speech_device=='cpu' and self.speech_model_name!='base':
                try:
                    self.wake_model=self.whisper_factory('base',device='cpu',compute_type='int8',
                        download_root=str(BASE/'models'),local_files_only=True,cpu_threads=max(1,min(4,(os.cpu_count() or 2)//2)))
                    self.wake_model_name='base'
                except Exception:
                    self.emit('notice','고속 호출 모델 base가 준비되지 않아 기존 모델을 사용합니다.')
            self.emit('speech_backend',f'Whisper {self.speech_model_name} · {self.speech_device.upper()}'+(' / 호출 base' if self.wake_model else '')+(' / 음성 감지 지원' if self.vad_model else ' / 신호 감지'))
            self.init_voice()
            logging.info('Speech model ready; listening')
            while not self.stop.is_set():
                self.reset_mic.clear()
                if self.timer_deadline is not None and time.monotonic() >= self.timer_deadline:
                    self.timer = None
                    self.timer_deadline = None
                    self.emit('timer_done', '')
                try: typed = self.typed.get_nowait()
                except queue.Empty: typed = None
                if typed is not None:
                    self.emit('heard',typed[1]+' 실행' if isinstance(typed,tuple) else typed)
                    try:
                        if isinstance(typed,tuple) and typed[0]=='launch_selected': self.request_app(typed[1])
                        elif typed==('speech_test','마이크 테스트'):
                            if self.paused.is_set():
                                self.emit('notice','마이크가 꺼져 있습니다. 먼저 켜 주세요.')
                            else:
                                self.emit('state','음성 인식 테스트 · 실행 안 함')
                                wave=self.capture(timeout=10,ready=True)
                                result=self.transcribe(wave,confirmation=True)
                                self.emit('heard',result or '(인식 결과 없음)')
                                self.emit('answer','테스트 완료: 인식한 내용은 실행하지 않았습니다.')
                                self.emit('notice','음성 인식 테스트 완료. 진단 탭에서 인식한 말을 확인하세요.')
                        else: self.execute(typed)
                    except Exception:
                        logging.exception('Typed command failed'); self.say('명령을 처리하지 못했습니다.')
                    continue
                if self.paused.is_set():
                    self.manual.clear()
                    self.emit('state','마이크 꺼짐')
                    self.stop.wait(.3)
                    continue
                self.emit('state','대기 중 · 아틀라스라고 불러 주세요')
                voice_session = False
                finished = False
                self.conversation_active=False
                try:
                    if self.manual.is_set():
                        self.manual.clear()
                        command = ''
                    else:
                        text = self.transcribe(self.capture(standby=True), standby=True)
                        if text and wake_command(text) is not None:
                            self.emit('wake_heard', text)
                        if self.reset_mic.is_set() or not self.typed.empty(): continue
                        if self.paused.is_set() or self.stop.is_set():
                            continue
                        if self.manual.is_set():
                            self.manual.clear(); command = ''
                        else:
                            command = wake_command(text)
                    if command is None:
                        continue
                    voice_session = True
                    self.emit('voice_show', '')
                    self.emit('state', '호출 성공 · 명령 대기')
                    if not command:
                        self.emit('answer','말씀해 주세요. (알림음 후 명령)')
                        if config().get('spoken_wake',False):
                            self.say('네, 말씀해 주세요.')
                        if self.paused.is_set() or self.stop.is_set():
                            continue
                        self.emit('state','듣는 중 · 지금 말씀해 주세요')
                        command = self.transcribe(self.capture(timeout=8,ready=True))
                        if self.reset_mic.is_set() or not self.typed.empty(): continue
                    if self.paused.is_set() or self.stop.is_set():
                        continue
                    if command:
                        self.emit('heard', command)
                        self.execute(command,voice=True)
                        # Keep a bounded conversation window for general AI answers.
                        # Only active voice sessions may extend; never listen during TTS.
                        if (self.conversation_active or config().get('followup', True)) and (self.conversation_active or chrome_voice_intent(command)!='confirm'):
                            for turn in range(10 if self.conversation_active else 5):
                                conversational=bool(config().get('ai_enabled',False) and (self.conversation_active or (config().get('conversation_mode',True) and self.dialogue_turn)))
                                if turn>=2 and not conversational: break
                                if (dialogue_control(command) in ('end','pause') or self.paused.is_set() or self.stop.is_set() or self.reset_mic.is_set()
                                        or not self.typed.empty() or classify(command)[0] in ('sleep','pause')
                                        or '업데이트' in normalize(command)
                                        or preference_command(command) is not None):
                                    break
                                wait=18 if self.conversation_active else 12 if conversational else 6
                                self.emit('state',f'듣는 중 · 추가 대화 {wait}초' if conversational else '추가 명령 대기 · 6초')
                                nxt = self.transcribe(self.capture(timeout=wait,ready=not conversational))
                                if not nxt or self.paused.is_set() or self.stop.is_set() or self.reset_mic.is_set() or not self.typed.empty():
                                    break
                                command = wake_command(nxt)
                                command = nxt if command is None else command
                                if not command:
                                    break
                                self.emit('heard',command)
                                self.execute(command,voice=True)
                                if not self.conversation_active and chrome_voice_intent(command)=='confirm': break
                    else:
                        self.say('잘 듣지 못했어요. 다시 한번 말씀해 주세요.')
                        if not self.paused.is_set() and not self.stop.is_set() and not self.reset_mic.is_set() and self.typed.empty():
                            self.emit('state','듣는 중 · 다시 말씀해 주세요')
                            retry_command=self.transcribe(self.capture(timeout=6,ready=True))
                            if retry_command and not self.paused.is_set() and not self.stop.is_set() and not self.reset_mic.is_set() and self.typed.empty():
                                repeated=wake_command(retry_command)
                                retry_command=retry_command if repeated is None else repeated
                                if retry_command:
                                    self.emit('heard',retry_command)
                                    self.execute(retry_command,voice=True)
                    time.sleep(.15)
                    finished = True
                except sd.PortAudioError:
                    self.emit('notice','마이크를 열 수 없습니다. 연결 및 Windows 마이크 권한을 확인하세요.')
                    self.emit('state','마이크 연결 오류 · 재시도 중')
                    if not getattr(self, '_mic_error_shown', False):
                        self.emit('show','')
                        self._mic_error_shown = True
                    self.stop.wait(3)
                except Exception:
                    logging.exception('Assistant loop failure')
                    self.emit('notice','일시적인 처리 오류가 발생했습니다. 다시 시도합니다.')
                    self.stop.wait(1)
                finally:
                    self.conversation_active=False
                    if voice_session and finished and not self.paused.is_set() and not self.stop.is_set():
                        self.emit('voice_done', '')
        except Exception:
            logging.exception('Assistant initialization failed')
            self.emit('state','시작 실패')
            self.emit('show','')
            self.emit('notice','ATLAS 설치 프로그램 또는 설치 폴더를 확인해 주세요. jarvis-error.log에서 원인을 확인할 수 있습니다.')



class UI:
    def __init__(self, root):
        self.root = root
        self.events = queue.Queue()
        self.worker = Assistant(self.events)
        self.tray = None
        self.closed = False
        self.update_busy = False
        self.ai_busy = False
        self.speech_download_busy = False
        self.voice_catalog = []
        self.neural_setup_busy=False
        self.hide_timer = None
        self.voice_auto_hide = False
        self.auto_hide_enabled = tk.BooleanVar(value=bool(config().get('auto_hide', True)))
        self.followup_enabled = tk.BooleanVar(value=bool(config().get('followup', True)))
        self.spoken_wake = tk.BooleanVar(value=bool(config().get('spoken_wake', False)))
        root.bind_all('<ButtonPress>', self.cancel_auto_hide, add='+')
        root.bind_all('<KeyPress>', self.cancel_auto_hide, add='+')
        root.title('ATLAS | Voice Console')
        root.geometry('440x490')
        root.minsize(360,420)
        root.configure(bg='#080f1c')
        root.protocol('WM_DELETE_WINDOW',self.hide)
        bg='#080f1c'; panel='#111e30'; edge='#233b54'; cyan='#63e6ff'; muted='#94a8be'
        self.theme=(bg,panel,edge,cyan,muted)
        style=ttk.Style(root)
        style.theme_use('clam')
        style.configure('Atlas.TCombobox',fieldbackground='#192c42',background='#233b54',foreground='#e5eff8',arrowcolor=cyan,selectbackground='#192c42',selectforeground='#e5eff8',bordercolor=edge,lightcolor=edge,darkcolor=edge)
        style.map('Atlas.TCombobox',fieldbackground=[('readonly','#192c42')],foreground=[('readonly','#e5eff8')])
        style.configure('Atlas.Horizontal.TProgressbar',troughcolor='#192c42',background=cyan,bordercolor=panel,lightcolor=cyan,darkcolor=cyan)
        def label(parent,text='',**kw):
            return tk.Label(parent,text=text,bg=kw.pop('bg',panel),fg=kw.pop('fg','#e5eff8'),font=kw.pop('font',('맑은 고딕',10)),**kw)
        def button(parent,text,action,primary=False,**kw):
            return tk.Button(parent,text=text,command=action,bg=cyan if primary else '#1b2e45',fg=bg if primary else '#e5eff8',activebackground='#a5f3ff' if primary else '#304b67',activeforeground=bg if primary else 'white',disabledforeground='#64778c',relief='flat',bd=0,padx=12,pady=8,font=('맑은 고딕',10,'bold' if primary else 'normal'),cursor='hand2',**kw)
        header=tk.Frame(root,bg=bg);header.pack(fill='x',padx=22,pady=(17,10))
        label(header,'A T L A S',bg=bg,fg=cyan,font=('Segoe UI',23,'bold')).pack(side='left')
        label(header,VERSION,bg=bg,fg=muted,font=('Segoe UI',9)).pack(side='left',padx=10)
        button(header,'설정',self.show_settings).pack(side='right')
        body=tk.Frame(root,bg=bg);body.pack(fill='both',expand=True,padx=18,pady=(0,16))
        left=tk.Frame(body,bg=panel,highlightbackground=edge,highlightthickness=1)
        left.pack(fill='both',expand=True)
        label(left,'VOICE LINK',fg=muted,font=('Segoe UI',11,'bold')).pack(pady=(13,0))
        self.orb=tk.Canvas(left,width=300,height=250,bg=panel,highlightthickness=0)
        self.orb.pack(pady=(4,0),fill='both',expand=True)
        self.orb.bind('<Configure>',lambda e:self.draw_orb())
        self.state=tk.StringVar(value='시작 중')
        label(left,fg=cyan,font=('맑은 고딕',13,'bold'),textvariable=self.state,wraplength=320).pack(padx=12,pady=(0,8))
        self.meter=ttk.Progressbar(left,maximum=100,style='Atlas.Horizontal.TProgressbar')
        self.meter.pack(fill='x',padx=42,pady=3)
        self.speech_backend=tk.StringVar(value='음성 엔진 준비 중')
        self.voice_backend=tk.StringVar(value='출력 엔진: 아직 재생 전')
        self.ai_latency=tk.StringVar(value='AI 답변 생성: 아직 측정 전')
        self.tts_latency=tk.StringVar(value='신경망 음성 합성: 아직 측정 전')
        self.speech_stats=tk.StringVar(value='명령: 아직 인식 시간 측정 전')
        self.wake_stats=tk.StringVar(value='호출: 아직 인식 시간 측정 전')
        controls=tk.Frame(left,bg=panel);controls.pack(pady=(13,16))
        button(controls,'호출',self.manual,primary=True).pack(side='left',padx=3)
        self.pause_button=button(controls,'마이크 끄기',self.toggle_pause);self.pause_button.pack(side='left',padx=3)
        button(controls,'숨기기',self.hide).pack(side='left',padx=3)
        self.notice=tk.StringVar(value='LOCAL MODE · 음성은 PC 내부에서 처리됩니다.')
        self.build_settings(label,button)
        self.orb_level=0
        self.orb_phase=0
        self.orb_tick()
        self.make_tray()
        threading.Thread(target=self.worker.run,daemon=True).start()
        root.after(100,self.poll)
        root.after(3000,lambda:self.check_update(False))
        if '--minimized' in sys.argv or '--hidden' in sys.argv:
            root.iconify()

    def build_settings(self,label,button):
        bg,panel,edge,cyan,muted=self.theme
        win=tk.Toplevel(self.root)
        win.withdraw()
        self.settings_window=win
        win.title('ATLAS | Control Center')
        win.geometry('680x680')
        win.minsize(620,560)
        win.configure(bg=bg)
        win.transient(self.root)
        win.protocol('WM_DELETE_WINDOW',self.close_settings)
        title=tk.Frame(win,bg=bg);title.pack(fill='x',padx=18,pady=14)
        label(title,'CONTROL CENTER',bg=bg,fg=cyan,font=('Segoe UI',18,'bold')).pack(side='left')
        label(title,'설정 · '+VERSION,bg=bg,fg=muted).pack(side='right')
        style=ttk.Style(win)
        style.configure('Atlas.TNotebook',background=bg,borderwidth=0)
        style.configure('Atlas.TNotebook.Tab',background='#192c42',foreground='#b9cadd',padding=(15,10),font=('맑은 고딕',10))
        style.map('Atlas.TNotebook.Tab',background=[('selected',panel)],foreground=[('selected',cyan)])
        tabs=ttk.Notebook(win,style='Atlas.TNotebook')
        tabs.pack(fill='both',expand=True,padx=18,pady=(0,10))
        audio=tk.Frame(tabs,bg=panel)
        general=tk.Frame(tabs,bg=panel)
        tools=tk.Frame(tabs,bg=panel)
        system=tk.Frame(tabs,bg=panel)
        diagnostics=tk.Frame(tabs,bg=panel)
        for page,title_text in ((audio,'음성'),(general,'일반'),(tools,'기능'),(system,'시스템'),(diagnostics,'진단')):
            tabs.add(page,text=title_text)
        label(audio,'음성 인식 및 출력',fg=cyan,font=('맑은 고딕',13,'bold')).pack(anchor='w',padx=16,pady=(14,4))
        settings=tk.Frame(audio,bg=panel);settings.pack(fill='x',padx=16,pady=(8,12))
        settings.columnconfigure(1,weight=1)
        label(settings,'마이크').grid(row=0,column=0,sticky='w',pady=4)
        self.mic=ttk.Combobox(settings,state='readonly',width=20,style='Atlas.TCombobox')
        self.mic.grid(row=0,column=1,sticky='ew',padx=5,pady=4)
        self.mic.bind('<<ComboboxSelected>>',self.mic_selected)
        button(settings,'갱신',self.refresh_mics).grid(row=0,column=2)
        self.refresh_mics()
        label(settings,'감도').grid(row=1,column=0,sticky='w',pady=4)
        self.sense=ttk.Combobox(settings,state='readonly',values=['낮음','보통','높음'],width=12,style='Atlas.TCombobox')
        self.sense.grid(row=1,column=1,sticky='ew',padx=5,pady=4)
        self.sense.current(max(0,min(2,int(config().get('sensitivity',3))-1)))
        self.sense.bind('<<ComboboxSelected>>',lambda e:self.change_setting(sensitivity=self.sense.current()+1))
        label(settings,'인식 모드').grid(row=2,column=0,sticky='w',pady=4)
        self.speech=ttk.Combobox(settings,state='readonly',values=['고속','균형','정밀'],width=12,style='Atlas.TCombobox')
        self.speech.grid(row=2,column=1,sticky='ew',padx=5,pady=4)
        modes=['fast','balanced','precise'];selected=config().get('speech_mode','balanced')
        self.speech.current(modes.index(selected) if selected in modes else 1)
        self.speech.bind('<<ComboboxSelected>>',lambda e:self.change_setting(speech_mode=modes[self.speech.current()]))
        label(settings,'처리 장치').grid(row=3,column=0,sticky='w',pady=4)
        self.accel=ttk.Combobox(settings,state='readonly',values=['CPU','GPU 자동'],width=12,style='Atlas.TCombobox')
        self.accel.grid(row=3,column=1,sticky='ew',padx=5,pady=4)
        self.accel.current(1 if config().get('speech_acceleration')=='auto' else 0)
        self.accel.bind('<<ComboboxSelected>>',self.acceleration_selected)
        button(settings,'음성 모델',self.speech_model_settings).grid(row=3,column=2)
        self.fast_wake=tk.BooleanVar(value=bool(config().get('fast_wake',False)))
        self.voice_gate=tk.BooleanVar(value=bool(config().get('voice_gate',True)))
        self.app_hotwords=tk.BooleanVar(value=bool(config().get('app_hotwords',True)))
        tk.Checkbutton(audio,text='고속 호출 모델 (CPU, base 필요 · 재시작 적용)',variable=self.fast_wake,command=lambda:self.change_setting(fast_wake=bool(self.fast_wake.get())),bg=panel,fg='#e5eff8',selectcolor='#192c42',activebackground=panel,activeforeground=cyan).pack(anchor='w',padx=16,pady=2)
        tk.Checkbutton(audio,text='음성과 주변 소음 구별 (로컬 VAD)',variable=self.voice_gate,command=lambda:self.change_setting(voice_gate=bool(self.voice_gate.get())),bg=panel,fg='#e5eff8',selectcolor='#192c42',activebackground=panel,activeforeground=cyan).pack(anchor='w',padx=16,pady=2)
        tk.Checkbutton(audio,text='앱 이름 우선 인식 (일반 대화에는 적용하지 않음)',variable=self.app_hotwords,command=lambda:self.change_setting(app_hotwords=bool(self.app_hotwords.get())),bg=panel,fg='#e5eff8',selectcolor='#192c42',activebackground=panel,activeforeground=cyan).pack(anchor='w',padx=16,pady=2)
        button(audio,'목소리 설정',self.voice_settings).pack(anchor='w',padx=16,pady=5)
        label(audio,textvariable=self.voice_backend,fg=muted).pack(anchor='w',padx=16,pady=(5,2))
        label(audio,textvariable=self.speech_backend,fg=muted).pack(anchor='w',padx=16,pady=(5,2))
        label(audio,textvariable=self.wake_stats,fg=muted,wraplength=550).pack(anchor='w',padx=16,pady=2)
        label(audio,textvariable=self.speech_stats,fg=muted,wraplength=550).pack(anchor='w',padx=16,pady=2)
        label(diagnostics,textvariable=self.ai_latency,fg=muted,wraplength=550).pack(anchor='w',padx=18,pady=4)
        label(diagnostics,textvariable=self.tts_latency,fg=muted,wraplength=550).pack(anchor='w',padx=18,pady=2)
        button(diagnostics,'음성 인식 테스트 (명령 실행 안 함)',lambda:self.worker.typed.put(('speech_test','마이크 테스트'))).pack(anchor='w',padx=18,pady=3)
        label(general,'사용 방식',fg=cyan,font=('맑은 고딕',13,'bold')).pack(anchor='w',padx=16,pady=14)
        for text,var,action in (
            ('명령 후 자동 숨기기 (10초)',self.auto_hide_enabled,self.save_auto_hide),
            ('연속 명령 듣기 (최대 2회)',self.followup_enabled,lambda:self.change_setting(followup=bool(self.followup_enabled.get()))),
            ('호출 시 음성 인사',self.spoken_wake,lambda:self.change_setting(spoken_wake=bool(self.spoken_wake.get())))):
            tk.Checkbutton(general,text=text,variable=var,command=action,bg=panel,fg='#e5eff8',selectcolor='#192c42',activebackground=panel,activeforeground=cyan,font=('맑은 고딕',11)).pack(anchor='w',padx=16,pady=7)
        cityrow=tk.Frame(general,bg=panel);cityrow.pack(anchor='w',padx=16,pady=12)
        label(cityrow,'날씨 도시').pack(side='left',padx=(0,8))
        self.city=ttk.Combobox(cityrow,state='readonly',values=sorted(CITIES),width=16,style='Atlas.TCombobox')
        self.city.pack(side='left');self.city.set(config().get('city','부산'))
        self.city.bind('<<ComboboxSelected>>',lambda e:self.change_setting(city=self.city.get()))
        label(tools,'AI 및 앱 관리',fg=cyan,font=('맑은 고딕',13,'bold')).pack(anchor='w',padx=16,pady=14)
        for text,action in (('AI 대화 설정',self.ai_settings),('기억 관리',self.memory_manage),('설치된 앱 목록',lambda:self.app_picker([])),('온라인 학습 검색 도움말',self.reference_help)):
            button(tools,text,action).pack(fill='x',padx=16,pady=5)
        label(system,'업데이트 및 실행',fg=cyan,font=('맑은 고딕',13,'bold')).pack(anchor='w',padx=16,pady=14)
        for text,action in (('업데이트 확인',lambda:self.check_update(True)),('업데이트 배포처 설정',self.set_update_repo),('로그인 시 자동 실행 켜기',lambda:self.startup(True)),('자동 실행 끄기',lambda:self.startup(False)),('완전 종료',self.request_quit)):
            button(system,text,action).pack(fill='x',padx=16,pady=4)
        label(diagnostics,'최근 명령 · 응답 확인 (저장하지 않음)',fg=cyan,font=('맑은 고딕',12,'bold')).pack(anchor='w',padx=18,pady=(12,4))
        self.heard=tk.StringVar(value='아틀라스라고 불러 보세요.')
        self.answer=tk.StringVar(value='음성 또는 텍스트로 명령할 수 있습니다.')
        for title,var,height in [('YOU  /  인식한 말',self.heard,3),('ATLAS  /  응답',self.answer,4)]:
            label(diagnostics,title,fg=cyan if title.startswith('ATLAS') else muted,font=('Segoe UI',10,'bold')).pack(anchor='w',padx=18,pady=(5,3))
            card=tk.Frame(diagnostics,bg='#17273b')
            card.pack(fill='both' if height==4 else 'x',expand=(height==4),padx=18,pady=(0,8))
            box=tk.Text(card,height=height,wrap='word',bg='#17273b',fg='#e5eff8',font=('맑은 고딕',11),padx=12,pady=8,relief='flat',bd=0)
            bar=ttk.Scrollbar(card,orient='vertical',command=box.yview)
            box.configure(yscrollcommand=bar.set)
            bar.pack(side='right',fill='y')
            box.pack(side='left',fill='both',expand=True)
            def refresh_text(*args,widget=box,value=var):
                widget.configure(state='normal')
                widget.delete('1.0','end')
                widget.insert('1.0',value.get())
                widget.configure(state='disabled')
            var.trace_add('write',refresh_text)
            refresh_text()
        self.context_actions=tk.Frame(diagnostics,bg=panel)
        self.reference_url=''
        self.source_button=button(self.context_actions,'자료 출처',self.open_reference_source)
        self.appbar=tk.Frame(self.context_actions,bg=panel)
        appbuttons=tk.Frame(self.appbar,bg=panel);appbuttons.pack(fill='x')
        button(appbuttons,'앱 목록',lambda:self.app_picker([])).pack(side='left')
        button(appbuttons,'재확인',lambda:self.worker.typed.put('실행 확인')).pack(side='left',padx=4)
        button(appbuttons,'재실행',lambda:self.worker.typed.put('다시 실행')).pack(side='left')
        self.app_indicator=tk.StringVar(value='')
        label(self.appbar,textvariable=self.app_indicator,fg=cyan,font=('맑은 고딕',9),wraplength=300).pack(anchor='w',pady=3)
        self.appbar.pack_forget()
        self.context_actions.pack_forget()
        typedrow=tk.Frame(diagnostics,bg=panel);typedrow.pack(fill='x',padx=18,pady=(8,12),side='bottom')
        self.typedrow=typedrow
        self.input=tk.Entry(typedrow,font=('맑은 고딕',11),bg='#192c42',fg='white',insertbackground=cyan,relief='flat',bd=6)
        self.input.pack(side='left',fill='x',expand=True)
        self.input.bind('<Return>',lambda e:self.send_text())
        button(typedrow,'전송',self.send_text,primary=True).pack(side='left',padx=(8,0))
        footer=tk.Frame(win,bg=bg);footer.pack(fill='x',padx=18,pady=(0,12))
        button(footer,'닫기',self.close_settings,primary=True).pack(side='right')
        label(footer,textvariable=self.notice,bg=bg,fg=muted,wraplength=460,justify='left',font=('맑은 고딕',9)).pack(side='left',fill='x',expand=True,padx=(0,8))

    def show_settings(self):
        self.cancel_auto_hide()
        self.root.deiconify()
        self.settings_window.deiconify()
        self.settings_window.lift()
        self.settings_window.focus_set()

    def close_settings(self):
        self.settings_window.withdraw()

    def settings_visible(self):
        return hasattr(self,'settings_window') and self.settings_window.state()=='normal'

    def show_context_actions(self):
        has_source=bool(self.reference_url)
        has_app=bool(self.app_indicator.get())
        if has_source or has_app:
            if not self.context_actions.winfo_manager():
                self.context_actions.pack(fill='x',padx=18,pady=4,before=self.typedrow)
        else:
            self.context_actions.pack_forget()
        if has_source:
            if not self.source_button.winfo_manager(): self.source_button.pack(side='top',anchor='w',pady=2)
        else: self.source_button.pack_forget()
        if has_app:
            if not self.appbar.winfo_manager(): self.appbar.pack(side='top',fill='x',pady=2)
        else: self.appbar.pack_forget()

    def draw_orb(self):
        if not hasattr(self,'orb'): return
        c=self.orb
        w=max(1,c.winfo_width()); h=max(1,c.winfo_height())
        x=w/2;y=h/2
        c.delete('all')
        state=self.state.get() if hasattr(self,'state') else ''
        paused=self.worker.paused.is_set()
        active=any(t in state for t in ('듣는 중','명령 대기','인식 중'))
        thinking=any(t in state for t in ('생각','조회','확인 중','합성 중'))
        color='#53677d' if paused else '#a78bfa' if thinking else '#66efff' if active else '#37b8e3' if '말하는 중' in state else '#4e91b6'
        phase=getattr(self,'orb_phase',0);level=getattr(self,'orb_level',0)
        scale=max(.25,min(1.35,(min(w,h)-8)/230))
        def ring(r):
            r*=scale;return x-r,y-r,x+r,y+r
        for i in range(0,360,6):
            t=math.radians(i);inner=(106 if i%30==0 else 110)*scale
            outer=115*scale
            c.create_line(x+inner*math.cos(t),y+inner*math.sin(t),x+outer*math.cos(t),y+outer*math.sin(t),fill='#38546c' if i%30==0 else '#1e3549')
        for radius,col in ((101,'#25475f'),(90,'#1e3549'),(72,'#31536b'),(49,'#243c56')):
            c.create_oval(*ring(radius),outline=col,width=1)
        c.create_arc(*ring(99),start=phase,extent=108,style='arc',outline=color,width=3)
        c.create_arc(*ring(91),start=-phase*1.5,extent=75,style='arc',outline=color,width=2)
        c.create_arc(*ring(99),start=phase+180,extent=58,style='arc',outline=color,width=2)
        for radius in range(46,8,-3):
            f=(46-radius)/46
            shade=f'#{int(12+8*f):02x}{int(28+28*f):02x}{int(45+30*f):02x}'
            c.create_oval(*ring(radius),fill=shade,outline='')
        for i in range(13):
            amp=(9+level*.22)*(0.4+0.6*abs(math.sin(i*.9+phase*.05)))
            if not active: amp*=.55
            px=x+(i-6)*6*scale
            c.create_line(px,y-amp*scale,px,y+amp*scale,fill=color,width=2,capstyle='round')
        c.create_text(x,y+63*scale,text='OFFLINE' if paused else 'PROCESSING' if thinking else 'LISTENING' if active else 'SPEAKING' if '말하는 중' in state else 'STANDBY',fill=color,font=('Segoe UI',8,'bold'))

    def orb_tick(self):
        if self.closed:return
        if self.root.state()!='iconic':
            self.orb_phase=(self.orb_phase+5)%360
            self.orb_level=max(0,self.orb_level*.90)
            self.draw_orb()
        self.root.after(85,self.orb_tick)

    def prepare_neural_voice(self, parent):
        if self.neural_setup_busy:
            messagebox.showinfo('ATLAS','음성 모델 준비가 진행 중입니다.',parent=parent)
            return
        if not messagebox.askyesno('신경망 음성 준비','Supertonic 3 패키지와 약 400MB의 모델을 다운로드합니다. 별도 Python 환경에 설치하며, 음성 및 대화는 외부 서버로 전송하지 않습니다. 인터넷 연결과 여유 공간이 필요합니다. 진행할까요?',parent=parent):
            return
        self.neural_setup_busy=True
        self.notice.set('신경망 음성 준비 중 · 기존 음성은 계속 사용할 수 있습니다.')
        def task():
            flags=getattr(subprocess,'CREATE_NO_WINDOW',0)
            python=Path(sys.executable).with_name('python.exe')
            try:
                with (BASE/'neural-setup.log').open('w',encoding='utf-8') as log:
                    def run(args,timeout):
                        subprocess.run(args,cwd=BASE,stdout=log,stderr=subprocess.STDOUT,check=True,timeout=timeout,creationflags=flags)
                    if not NEURAL_PYTHON.is_file():
                        run([str(python),'-m','venv',str(NEURAL_PYTHON.parent.parent)],180)
                    NEURAL_READY.unlink(missing_ok=True)
                    run([str(NEURAL_PYTHON),'-m','pip','--isolated','install','--disable-pip-version-check','--index-url','https://pypi.org/simple','--only-binary=:all:',NEURAL_PACKAGE],900)
                    run([str(NEURAL_PYTHON),str(BASE/'jarvis_core.py'),'--prepare-neural-voice'],900)
                    NEURAL_READY.write_text('ready',encoding='ascii')
                self.events.put(('neural_setup_result',True))
            except Exception:
                logging.exception('Neural voice setup failed')
                self.events.put(('neural_setup_result',False))
        threading.Thread(target=task,daemon=True).start()

    def voice_settings(self):
        self.cancel_auto_hide()
        dialog=tk.Toplevel(self.root);dialog.title('ATLAS · 목소리')
        dialog.transient(self.settings_window if self.settings_visible() else self.root);dialog.grab_set();dialog.geometry('570x550')
        tk.Label(dialog,text='음성 출력 설정',font=('맑은 고딕',14,'bold')).pack(pady=12)
        backend=tk.StringVar(value='신경망 음성' if config().get('voice_backend')=='neural' else 'Windows 기본 음성')
        ttk.Combobox(dialog,textvariable=backend,values=('Windows 기본 음성','신경망 음성'),state='readonly',width=36).pack(pady=5)
        choices=list(self.voice_catalog)
        labels=[f'{name} ({i+1})' for i,(_,name) in enumerate(choices)]
        tk.Label(dialog,text='Windows 목소리').pack()
        combo=ttk.Combobox(dialog,state='readonly',values=labels,width=42);combo.pack(pady=4)
        if choices:combo.current(next((i for i,(id,_) in enumerate(choices) if id==config().get('voice_id')),0))
        tk.Label(dialog,text='신경망 목소리 · 밝은 F2 / 또렷한 F4 / 부드러운 F5').pack()
        nv=tk.StringVar(value=config().get('neural_voice','F2'))
        ttk.Combobox(dialog,textvariable=nv,values=NEURAL_VOICES,state='readonly').pack(pady=5)
        presetrow=tk.Frame(dialog);presetrow.pack(pady=3)
        for title,code in VOICE_PRESETS.items():
            tk.Button(presetrow,text=title,command=lambda v=code:nv.set(v)).pack(side='left',padx=2)
        rate=tk.StringVar(value=config().get('voice_rate','자연스럽게'))
        ttk.Combobox(dialog,textvariable=rate,values=('차분하게','자연스럽게','빠르게'),state='readonly').pack(pady=5)
        quality=tk.StringVar(value=config().get('neural_quality','고음질'))
        tk.Label(dialog,text='신경망 합성 품질 (높을수록 연산 시간 증가)').pack()
        ttk.Combobox(dialog,textvariable=quality,values=tuple(NEURAL_QUALITY),state='readonly').pack(pady=5)
        tk.Button(dialog,text='신경망 음성 준비 (최초 1회)',command=lambda:self.prepare_neural_voice(dialog)).pack(pady=6)
        tk.Label(dialog,text='모델 준비 상태: '+('준비됨' if NEURAL_READY.is_file() else '미준비')+' · 준비 후 다시 설정을 열어 주세요.').pack()
        def save(preview=False):
            use_neural=backend.get()=='신경망 음성'
            if use_neural and not NEURAL_READY.is_file():
                messagebox.showinfo('ATLAS','신경망 음성을 먼저 준비해 주세요.',parent=dialog);return
            kwargs={'voice_rate':rate.get(),'voice_backend':'neural' if use_neural else 'windows','neural_voice':nv.get(),'neural_quality':quality.get()}
            if choices and combo.current()>=0:kwargs['voice_id']=choices[combo.current()][0]
            self.change_setting(**kwargs)
            self.worker.neural_failed=False
            if preview:self.worker.typed.put('목소리 테스트')
            else:dialog.destroy()
        row=tk.Frame(dialog);row.pack(pady=10)
        tk.Button(row,text='미리 듣기',command=lambda:save(True)).pack(side='left',padx=6)
        tk.Button(row,text='저장',command=save).pack(side='left',padx=6)
        tk.Label(dialog,textvariable=self.voice_backend,wraplength=500).pack(pady=2)
        tk.Label(dialog,text='준비 후 오프라인 합성 · 오류 시 Windows 음성으로 복귀').pack()

    def app_picker(self,suggestions):
        self.cancel_auto_hide()
        self.root.deiconify()
        dialog=tk.Toplevel(self.root);dialog.title('ATLAS · 설치된 앱')
        dialog.transient(self.settings_window if self.settings_visible() else self.root);dialog.geometry('480x420')
        tk.Label(dialog,text='실행할 앱을 선택하세요',font=('맑은 고딕',14,'bold')).pack(pady=10)
        query=tk.StringVar()
        ttk.Entry(dialog,textvariable=query).pack(fill='x',padx=15,pady=4)
        listing=tk.Listbox(dialog,exportselection=False);listing.pack(fill='both',expand=True,padx=15,pady=5)
        names=[]
        def render(*args):
            listing.delete(0,'end')
            for name in names:
                if normalize(query.get()) in normalize(name):listing.insert('end',name)
        query.trace_add('write',render)
        def load():
            try: found=sorted({a[0] for a in installed_apps() if not blocked(a[0])},key=str.casefold)
            except Exception: found=[]
            self.events.put(('app_list_loaded',(dialog,listing,found)))
        self.app_list_render=(dialog,names,render)
        names.extend(suggestions);render()
        threading.Thread(target=load,daemon=True).start()
        def launch():
            index=listing.curselection()
            if not index:return
            name=listing.get(index[0])
            if messagebox.askyesno('앱 실행',f'{name} 실행을 요청할까요?',parent=dialog):
                self.worker.typed.put(('launch_selected',name))
                dialog.destroy()
        tk.Button(dialog,text='선택 앱 실행',command=launch).pack(pady=8)

    def speech_model_settings(self):
        self.cancel_auto_hide()
        if self.speech_download_busy:
            messagebox.showinfo('ATLAS','음성 모델 다운로드 중입니다.',parent=self.root)
            return
        dialog=tk.Toplevel(self.root);dialog.title('ATLAS · 음성 인식 모델')
        dialog.transient(self.settings_window if self.settings_visible() else self.root);dialog.grab_set()
        dialog.geometry('530x350')
        tk.Label(dialog,text='음성 인식 모델 선택',font=('맑은 고딕',14,'bold')).pack(pady=10)
        tk.Label(dialog,text='base / small: 경량 CPU용\nmedium: 정확도 우선\nlarge-v3-turbo: 고성능 다국어 모델 (GPU 권장)\nlarge-v3: 정확도 우선, 연산 부담 큼\n모델은 PC에 설치하며 음성은 외부로 전송하지 않습니다.',justify='left').pack(pady=8)
        selected=tk.StringVar(value=config().get('speech_model','small'))
        ttk.Combobox(dialog,textvariable=selected,values=SPEECH_MODELS,state='readonly').pack(pady=6)
        def save():
            if selected.get() not in SPEECH_MODELS:return
            self.change_setting(speech_model=selected.get())
            self.notice.set('음성 모델 설정 저장. 모델 준비 후 완전 종료하고 다시 실행하세요.')
            dialog.destroy()
        def download():
            model=selected.get()
            if model not in SPEECH_MODELS:return
            if not messagebox.askyesno('모델 다운로드',f'{model} 음성 모델을 공식 모델 저장소에서 내려받을까요? 저장 공간과 인터넷이 필요합니다.',parent=dialog):return
            dialog.destroy()
            self.speech_download_busy=True
            self.notice.set('음성 모델 다운로드 중…')
            def task():
                try:
                    from faster_whisper.utils import download_model
                    download_model(SPEECH_MODEL_REPOS.get(model,model),cache_dir=str(BASE/'models'))
                    self.events.put(('speech_download_result',(True,model)))
                except Exception:
                    logging.exception('Speech model download failed')
                    self.events.put(('speech_download_result',(False,model)))
            threading.Thread(target=task,daemon=True).start()
        row=tk.Frame(dialog);row.pack(pady=10)
        tk.Button(row,text='선택 모델 다운로드',command=download).pack(side='left',padx=5)
        tk.Button(row,text='설정 저장',command=save).pack(side='left',padx=5)

    def memory_manage(self):
        self.cancel_auto_hide()
        self.root.deiconify()
        self.root.lift()
        dialog=tk.Toplevel(self.root)
        dialog.title('ATLAS · 기억 관리')
        dialog.transient(self.settings_window if self.settings_visible() else self.root)
        dialog.grab_set()
        dialog.geometry('470x330')
        tk.Label(dialog,text='나의 학습 설정',font=('맑은 고딕',14,'bold')).pack(pady=10)
        tk.Label(dialog,text='직접 선택한 설정만 이 PC에 저장합니다.\n음성 녹음이나 대화 전문은 저장하지 않습니다.\n선택하지 않은 항목은 기억하지 않습니다.',justify='left').pack(pady=5)
        panel=tk.Frame(dialog)
        panel.pack(pady=5)
        prefs=read_preferences(PREFERENCES)
        fields={}
        for row,(key,choices) in enumerate(PREFERENCE_OPTIONS.items()):
            tk.Label(panel,text=PREFERENCE_LABELS[key]).grid(row=row,column=0,sticky='w',padx=6,pady=3)
            v=tk.StringVar(value=prefs.get(key,'미설정'))
            fields[key]=v
            ttk.Combobox(panel,textvariable=v,values=('미설정',)+choices,state='readonly',width=20).grid(row=row,column=1,pady=3)
        def save():
            try:
                write_preferences(PREFERENCES,{key:v.get() for key,v in fields.items()})
                self.worker.history_reset.set()
                self.notice.set('개인 설정 저장 완료. 다음 AI 답변부터 적용합니다.')
                dialog.destroy()
            except OSError:
                messagebox.showerror('ATLAS','기억 설정을 저장하지 못했습니다.',parent=dialog)
        def clear():
            if self.memory_clear(parent=dialog):
                for v in fields.values(): v.set('미설정')
        row=tk.Frame(dialog); row.pack(pady=10)
        tk.Button(row,text='저장',command=save).pack(side='left',padx=4)
        tk.Button(row,text='전체 삭제',command=clear).pack(side='left',padx=4)
        tk.Button(row,text='취소',command=dialog.destroy).pack(side='left',padx=4)

    def memory_clear(self,parent=None):
        self.cancel_auto_hide()
        self.root.deiconify()
        if not messagebox.askyesno('기억 삭제','저장된 학습 설정을 모두 지우고 현재 AI 대화 맥락도 초기화할까요?',parent=parent or self.root):
            return False
        try:
            write_preferences(PREFERENCES,{})
            self.worker.history_reset.set()
            self.notice.set('저장된 개인 설정을 삭제했습니다.')
            return True
        except OSError:
            self.notice.set('기억 설정을 삭제하지 못했습니다.')
            return False

    def memory_set(self,item):
        self.cancel_auto_hide()
        self.root.deiconify()
        self.root.lift()
        key,value=item
        if key not in PREFERENCE_OPTIONS or value not in PREFERENCE_OPTIONS[key]:
            return
        if not messagebox.askyesno('기억 저장',f'{PREFERENCE_LABELS[key]}: {value}\\n이 설정을 이 컴퓨터에 기억할까요?',parent=self.root):
            return
        try:
            prefs=read_preferences(PREFERENCES)
            prefs[key]=value
            write_preferences(PREFERENCES,prefs)
            self.worker.history_reset.set()
            self.notice.set('기억 저장 완료: '+PREFERENCE_LABELS[key]+' · '+value)
        except OSError:
            self.notice.set('기억 설정을 저장하지 못했습니다.')

    def reference_help(self):
        self.cancel_auto_hide()
        topics=', '.join(dict.fromkeys(REFERENCE_TOPICS.values()))
        messagebox.showinfo('온라인 학습 검색','한국어 위키백과의 짧은 첫 문단 발췌를 읽어 드립니다. 최신 뉴스나 모든 인터넷 검색을 지원하지 않으며, 내용은 틀릴 수 있습니다. 요청한 학습 주제만 전송합니다.\n\n예: 광합성 검색해서 알려 줘\n\n지원 주제: '+topics,parent=self.root)

    def open_reference_source(self):
        self.cancel_auto_hide()
        if self.reference_url.startswith('https://ko.wikipedia.org/wiki/'):
            webbrowser.open(self.reference_url)

    def ai_settings(self):
        self.cancel_auto_hide()
        if self.ai_busy:
            messagebox.showinfo('ATLAS','AI 모델 준비 작업이 진행 중입니다.',parent=self.root)
            return
        dialog = tk.Toplevel(self.root)
        dialog.title('ATLAS · AI 대화 설정')
        dialog.geometry('550x480')
        dialog.transient(self.settings_window if self.settings_visible() else self.root)
        dialog.grab_set()
        c = config()
        enabled = tk.BooleanVar(value=bool(c.get('ai_enabled', False)))
        conversation=tk.BooleanVar(value=bool(c.get('conversation_mode',True)))
        flexible=tk.BooleanVar(value=bool(c.get('flexible_intents',True)))
        model = tk.StringVar(value=selected_ai_model(c.get('ai_model','gemma3:1b')))
        tk.Label(dialog,text='로컬 AI 대화 · 선택 기능',font=('맑은 고딕',14,'bold')).pack(pady=12)
        tk.Label(dialog,text='일반 지식과 학습 질문에 답변합니다. 답변은 틀릴 수 있습니다.\nAI 답변은 컴퓨터 명령으로 실행되지 않습니다.\n최근 대화 맥락은 메모리에만 유지됩니다.',justify='left').pack(pady=5)
        tk.Checkbutton(dialog,text='AI 대화 사용',variable=enabled).pack(pady=5)
        ttk.Combobox(dialog,textvariable=model,values=list(AI_MODELS),state='readonly',width=23).pack(pady=5)
        tk.Label(dialog,text='추천: qwen3:4b-instruct (2.5GB)\n작은 PC: qwen2.5:3b (1.9GB)').pack()
        tk.Checkbutton(dialog,text='자연스러운 연속 대화 (일반 모드 최대 5회)',variable=conversation).pack(pady=4)
        tk.Checkbutton(dialog,text='AI 명령 의미 분석 (불확실한 실행은 확인)',variable=flexible).pack(pady=3)
        tk.Label(dialog,text='음성으로 대화 시작 → 최대 10회 추가 발화 / 대화 종료로 즉시 대기',wraplength=480).pack()
        def save():
            self.change_setting(ai_enabled=bool(enabled.get()),ai_model=selected_ai_model(model.get()),conversation_mode=bool(conversation.get()),flexible_intents=bool(flexible.get()),followup=bool(conversation.get()) or bool(self.followup_enabled.get()))
            if conversation.get(): self.followup_enabled.set(True)
            self.worker.history_reset.set()
        def check():
            save()
            dialog.destroy()
            self.prepare_ai(False)
        def download():
            save()
            dialog.destroy()
            self.prepare_ai(True)
        tk.Button(dialog,text='Ollama 공식 설치 페이지 열기',command=lambda:webbrowser.open('https://ollama.com/download/windows')).pack(pady=4)
        row=tk.Frame(dialog);row.pack(pady=4)
        tk.Button(row,text='연결 확인',command=check).pack(side='left',padx=4)
        tk.Button(row,text='선택 모델 준비',command=download).pack(side='left',padx=4)
        tk.Button(row,text='설정 저장',command=lambda:(save(),dialog.destroy())).pack(side='left',padx=4)
        tk.Button(dialog,text='대화 테스트',command=lambda:(save(),dialog.destroy(),self.worker.typed.put('안녕, 어떤 도움을 줄 수 있어?'))).pack(pady=3)
        tk.Button(dialog,text='대화 맥락 지우기',command=lambda:(self.worker.history_reset.set(),self.notice.set('대화 맥락 초기화 요청 완료.'))).pack(pady=4)

    def prepare_ai(self, download):
        if self.ai_busy:
            return
        model = selected_ai_model(config().get('ai_model','gemma3:1b'))
        if download and not messagebox.askyesno('AI 모델 다운로드',f'{model} ({AI_MODELS[model]}) 모델을 Ollama로 다운로드할까요? 인터넷과 저장 공간이 필요합니다.',parent=self.root):
            return
        self.ai_busy = True
        self.notice.set('Ollama 연결 확인 중…')
        def task():
            try:
                models = installed_ai_models()
            except (OSError, ValueError, KeyError, TypeError):
                self.events.put(('ai_result','Ollama에 연결되지 않습니다. 공식 페이지에서 설치하고 실행한 뒤 다시 연결 확인을 눌러 주세요.'))
                return
            try:
                if model in models:
                    result = model+' 준비 완료. AI 대화 사용을 켜면 질문할 수 있습니다.'
                elif download:
                    ok = pull_ai_model(model,lambda msg:self.events.put(('ai_progress',msg)),self.worker.stop)
                    result = model+' 준비 완료. AI 대화 사용을 켜 주세요.' if ok else '모델 준비가 완료되지 않았습니다.'
                else:
                    result = 'Ollama 연결 성공. 선택 모델이 없습니다. 선택 모델 준비를 눌러 주세요.'
                self.events.put(('ai_result',result))
            except Exception:
                logging.exception('AI setup failed')
                self.events.put(('ai_result','모델 다운로드에 실패했습니다. 인터넷 연결, 저장 공간, Ollama 상태를 확인하세요.'))
        threading.Thread(target=task,daemon=True).start()

    def set_update_repo(self):
        self.cancel_auto_hide()
        if self.update_busy: return
        repo=simpledialog.askstring('업데이트 배포처','신뢰하는 본인 또는 공식 GitHub 공개 저장소를 owner/repo 형식으로 입력하세요. 비우면 자동 확인이 꺼집니다. 이 저장소의 코드가 설치될 수 있습니다.',initialvalue=config().get('update_repo',''),parent=self.root)
        if repo is None: return
        repo=repo.strip()
        if repo and not jarvis_updater.valid_repo(repo):
            messagebox.showerror('ATLAS','owner/repo 형식으로 입력해 주세요.');return
        if repo and not messagebox.askyesno('배포처 확인',f'{repo}의 릴리스를 신뢰하시겠습니까? 설치는 매번 직접 승인해야 합니다.'):
            return
        save_config(update_repo=repo)
        self.notice.set('배포처 저장 완료.' if repo else '자동 업데이트 확인 꺼짐.')
        if repo: self.check_update(True)

    def check_update(self, manual=True):
        if manual: self.cancel_auto_hide()
        if self.update_busy: return
        repo=config().get('update_repo','')
        if not repo:
            if manual:
                self.root.deiconify();self.root.lift()
                messagebox.showinfo('ATLAS','아직 업데이트 배포처가 없습니다. 배포처 설정에서 신뢰하는 GitHub 저장소를 연결해 주세요.')
            return
        self.update_busy=True
        if manual:
            self.root.deiconify();self.root.lift()
            self.notice.set('새 버전 확인 중…')
        def task():
            try: self.events.put(('update_result',(jarvis_updater.check(repo),manual)))
            except Exception as exc:
                logging.warning('Update check failed: %s',exc);self.events.put(('update_failed',manual))
        threading.Thread(target=task,daemon=True).start()

    def offer_update(self, release, manual):
        self.update_busy=False
        if not release:
            if manual: self.notice.set('현재 최신 버전입니다.')
            return
        self.cancel_auto_hide()
        self.root.deiconify();self.root.lift()
        if not messagebox.askyesno('ATLAS 새 버전',f"현재 {VERSION} → {release['tag']}\n배포처: {release['repo']}\n다운로드 및 설치 후 다시 실행할까요?",parent=self.root): return
        self.update_busy=True;self.notice.set('업데이트 다운로드 및 검증 중…')
        def task():
            try:
                data=jarvis_updater.download(release)
                (BASE/'pending-release.zip').write_bytes(data)
                self.events.put(('update_ready',release))
            except Exception as exc:
                logging.warning('Update download failed: %s',exc);self.events.put(('update_failed',True))
        threading.Thread(target=task,daemon=True).start()

    def apply_update(self, release):
        try:
            subprocess.Popen([str(Path(sys.executable).with_name('pythonw.exe')),str(BASE/'jarvis_apply.py'),release['tag'],release['digest']],cwd=BASE)
        except OSError:
            self.update_busy=False;self.notice.set('업데이트 실행 실패. 기존 버전은 유지됩니다.');return
        self.quit()

    def send_text(self):
        text=self.input.get().strip()
        if text:
            self.input.delete(0,'end'); self.worker.typed.put(wake_command(text) or text)

    def acceleration_selected(self,event=None):
        requested='auto' if self.accel.current()==1 else 'cpu'
        self.change_setting(speech_acceleration=requested)
        self.notice.set('처리 장치 설정 저장: ATLAS를 완전 종료하고 다시 실행하면 적용됩니다. GPU 미지원 시 CPU로 돌아갑니다.')

    def change_setting(self, **kwargs):
        try:
            save_config(**kwargs)
            if any(k in kwargs for k in ('mic_device','sensitivity','speech_mode','voice_gate')): self.worker.reset_mic.set()
        except Exception: self.notice.set('설정을 저장하지 못했습니다.')

    def refresh_mics(self):
        self.devices=[None]; labels=['Windows 기본 마이크']
        try:
            import sounddevice as sd
            for i,d in enumerate(sd.query_devices()):
                if d['max_input_channels']>0:
                    self.devices.append(i);labels.append(f'{i}: {d["name"]}')
        except Exception: pass
        self.mic['values']=labels
        selected=config().get('mic_device')
        self.mic.current(self.devices.index(selected) if selected in self.devices else 0)

    def mic_selected(self,event=None):
        self.change_setting(mic_device=self.devices[self.mic.current()])

    def make_tray(self):
        try:
            import pystray
            from PIL import Image, ImageDraw
            im=Image.new('RGB',(64,64),'#0b1524'); d=ImageDraw.Draw(im)
            d.ellipse((5,5,59,59),outline='#75e3ff',width=4)
            d.arc((16,16,48,48),0,300,fill='#75e3ff',width=4)
            d.ellipse((27,27,37,37),fill='#ffffff')
            menu=pystray.Menu(pystray.MenuItem('창 열기',lambda *a:self.events.put(('show','')),default=True),
                              pystray.MenuItem('설정',lambda *a:self.events.put(('settings',''))),
                              pystray.MenuItem('마이크 켜기 / 끄기',lambda *a:self.events.put(('toggle',''))),
                              pystray.MenuItem('완전 종료',lambda *a:self.events.put(('quit',''))))
            self.tray=pystray.Icon('ATLAS',im,'ATLAS · 음성 비서',menu)
            threading.Thread(target=self.run_tray,daemon=True).start()
        except Exception:
            logging.exception('Tray initialization failed')
            self.tray=None

    def run_tray(self):
        try:
            self.tray.run()
        except Exception:
            logging.exception('Tray failed')
            self.events.put(('trayfailed',''))

    def startup(self,enable):
        try:
            set_startup(enable)
            self.notice.set('다음 Windows 로그인부터 자동 실행됩니다.' if enable else '자동 실행을 해제했습니다.')
        except Exception:
            logging.exception('Startup shortcut failed')
            messagebox.showerror('ATLAS','자동 실행 설정에 실패했습니다. 설치 경로를 확인하세요.')

    def manual(self):
        self.worker.paused.clear(); self.worker.manual.set(); self.pause_button.config(text='마이크 끄기')

    def toggle_pause(self):
        self.cancel_auto_hide()
        if self.worker.paused.is_set():
            self.worker.paused.clear();self.pause_button.config(text='마이크 끄기')
        else:
            self.worker.paused.set();self.worker.manual.clear();self.pause_button.config(text='마이크 켜기')
            self.state.set('마이크 정지 요청 중')

    def cancel_auto_hide(self, event=None):
        self.voice_auto_hide = False
        if self.hide_timer is not None:
            self.root.after_cancel(self.hide_timer)
            self.hide_timer = None

    def show_voice(self):
        self.cancel_auto_hide()
        self.voice_auto_hide = True
        self.root.deiconify(); self.root.lift()
        if self.settings_visible(): self.settings_window.lift()

    def schedule_auto_hide(self):
        if (self.voice_auto_hide and self.auto_hide_enabled.get()
                and not self.worker.paused.is_set() and not self.update_busy and not self.settings_visible()):
            if self.hide_timer is not None:
                self.root.after_cancel(self.hide_timer)
            self.hide_timer = self.root.after(10000, self.hide_after_voice)

    def hide_after_voice(self):
        self.hide_timer = None
        if (self.voice_auto_hide and self.auto_hide_enabled.get()
                and not self.worker.paused.is_set() and not self.update_busy and not self.settings_visible()):
            self.hide()

    def save_auto_hide(self):
        self.cancel_auto_hide()
        self.change_setting(auto_hide=bool(self.auto_hide_enabled.get()))

    def hide(self):
        self.cancel_auto_hide()
        self.close_settings()
        self.root.iconify()

    def request_quit(self):
        self.cancel_auto_hide()
        self.root.deiconify(); self.root.lift()
        if messagebox.askyesno('ATLAS 완전 종료', '완전히 종료하면 음성 호출이 중단됩니다. 종료하시겠습니까?', parent=self.root):
            self.quit()

    def quit(self):
        self.cancel_auto_hide()
        self.closed=True;self.worker.stop.set();self.worker.paused.set()
        self.worker.close_neural_voice()
        if self.tray:
            self.tray.stop()
        self.root.destroy()

    def poll(self):
        try:
            while True:
                kind,text=self.events.get_nowait()
                if kind=='state':
                    self.state.set(text)
                    if text in ('마이크 꺼짐','말하는 중','생각하는 중','날씨 조회 중'): self.meter['value']=0
                    self.pause_button.config(text='마이크 켜기' if self.worker.paused.is_set() else '마이크 끄기')
                elif kind=='level':
                    self.meter['value']=text
                    self.orb_level=text
                elif kind=='speech_stats': self.speech_stats.set(text)
                elif kind=='wake_stats': self.wake_stats.set(text)
                elif kind=='speech_backend': self.speech_backend.set(text)
                elif kind=='speech_download_result':
                    self.speech_download_busy=False
                    ok,model=text
                    if ok:
                        self.change_setting(speech_model=model)
                        self.notice.set(model+' 모델 준비 완료. 완전 종료 후 다시 실행하면 적용됩니다.')
                    else: self.notice.set('음성 모델 다운로드 실패. 인터넷과 저장 공간을 확인하세요.')
                elif kind in ('heard','wake_heard'):
                    self.heard.set(text)
                    if kind=='heard':
                        self.app_indicator.set('')
                        self.show_context_actions()
                elif kind=='answer': self.answer.set(text[:650])
                elif kind=='notice': self.notice.set(text)
                elif kind=='reference_source':
                    self.reference_url=text
                    self.show_context_actions()
                elif kind=='reference_help': self.reference_help()
                elif kind=='voice_catalog': self.voice_catalog=text
                elif kind=='voice_backend': self.voice_backend.set(text)
                elif kind=='ai_latency': self.ai_latency.set(text)
                elif kind=='tts_latency': self.tts_latency.set(text)
                elif kind=='neural_setup_result':
                    self.neural_setup_busy=False
                    self.notice.set('신경망 음성 준비 완료. 목소리 설정에서 선택하세요.' if text else '신경망 음성 준비 실패. neural-setup.log를 확인해 주세요.')
                    messagebox.showinfo('ATLAS',self.notice.get(),parent=self.root)
                elif kind=='app_result':
                    status,name=text
                    self.app_indicator.set('APP LINK  /  '+name+' · '+{'running':'프로세스 확인','requested':'실행 요청','missing':'찾지 못함','failed':'실패','blocked':'제한','unverified':'미확인'}.get(status,status))
                    self.show_context_actions()
                elif kind in ('app_picker','app_suggestions'): self.app_picker(text)
                elif kind=='app_list_loaded':
                    dialog,listing,names=text
                    if dialog.winfo_exists() and getattr(self,'app_list_render',(None,))[0] is dialog:
                        _,items,render=self.app_list_render
                        items[:]=names;render()
                elif kind=='intent_confirm':
                    self.cancel_auto_hide()
                    self.root.deiconify();self.root.lift()
                    if messagebox.askyesno('ATLAS · 명령 확인',f'다음 명령을 실행할까요?\n\n{text}',parent=self.root):
                        self.worker.typed.put(text)
                    else:
                        self.answer.set('명령을 취소했습니다.')
                elif kind=='chrome_confirm':
                    self.cancel_auto_hide()
                    self.root.deiconify();self.root.lift()
                    if messagebox.askyesno('ATLAS · 명령 확인','크롬을 실행할까요?',parent=self.root):
                        self.worker.typed.put('크롬 열어 줘')
                    else:
                        self.answer.set('명령을 취소했습니다.')
                elif kind=='memory_manage': self.memory_manage()
                elif kind=='memory_clear': self.memory_clear()
                elif kind=='memory_set': self.memory_set(text)
                elif kind=='ai_setup_needed':
                    self.notice.set('AI 대화 연결이 필요합니다. 설정 → 기능 → AI 대화 설정에서 확인하세요.')
                elif kind=='ai_progress': self.notice.set(text)
                elif kind=='ai_result':
                    self.ai_busy=False; self.notice.set(text)
                elif kind=='timer_done':
                    self.root.deiconify();self.root.lift();self.notice.set('타이머가 종료되었습니다.')
                    self.root.bell()
                elif kind=='update_check': self.check_update(True)
                elif kind=='update_result': self.offer_update(*text)
                elif kind=='update_ready':
                    self.apply_update(text)
                    if self.closed: return
                elif kind=='update_failed':
                    self.update_busy=False
                    if text: self.notice.set('업데이트 확인 또는 다운로드 실패. 배포처와 인터넷을 확인하세요.')
                elif kind=='voice_show': self.show_voice()
                elif kind=='voice_done': self.schedule_auto_hide()
                elif kind=='show': self.cancel_auto_hide();self.root.deiconify();self.root.lift()
                elif kind=='trayfailed': self.cancel_auto_hide();self.tray=None;self.root.deiconify()
                elif kind=='settings': self.show_settings()
                elif kind=='toggle': self.toggle_pause()
                elif kind=='quit':
                    self.request_quit()
                    if self.closed: return
        except queue.Empty:
            pass
        if not self.closed:
            self.root.after(100,self.poll)

if __name__ == '__main__':
    # A named Windows mutex prevents two listeners after repeated launches.
    mutex = None
    if os.name == 'nt':
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
        kernel.CreateMutexW.restype = ctypes.c_void_p
        mutex = kernel.CreateMutexW(None, False, 'Local\\JARVIS_VOICE_ASSISTANT_01')
        if mutex and ctypes.get_last_error() == 183:
            raise SystemExit(0)
    try:
        root=tk.Tk(); app=UI(root);root.mainloop()
    except Exception:
        logging.exception('UI startup failed')
        if os.name == 'nt':
            ctypes.windll.user32.MessageBoxW(None,'ATLAS 시작 실패. 설치 폴더의 jarvis-error.log를 확인해 주세요.','ATLAS',0x10)
        raise

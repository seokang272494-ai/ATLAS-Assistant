import io
import tempfile
from pathlib import Path
import json
import threading
import unittest
from unittest.mock import patch
import jarvis_core as core
import jarvis_features as features

class CoreTests(unittest.TestCase):
    def test_neural_voice_options(self):
        self.assertEqual(core.neural_voice_options('M1','자연스럽게'),('M1',1.05))
        self.assertEqual(core.neural_voice_options('F3','차분하게'),('F3',.95))
        self.assertEqual(core.neural_voice_options('untrusted','unknown'),('M1',1.05))
        self.assertEqual(len(core.NEURAL_VOICES),10)

    def test_conversation_models_and_voice_quality(self):
        self.assertEqual(core.selected_ai_model('qwen2.5:3b'),'qwen2.5:3b')
        self.assertEqual(core.selected_ai_model('qwen2.5:7b'),'qwen2.5:7b')
        self.assertEqual(core.NEURAL_QUALITY['고음질'],12)
        history=[{'role':'user','content':'고려에 대해 알려 줘'},{'role':'assistant','content':'고려는 왕건이 세웠습니다.'}]
        with patch.object(core,'ollama_open',return_value=io.BytesIO(b'{"message":{"content":"test answer"}}')) as request:
            core.local_ai('그 다음은?','qwen2.5:3b',history)
            payload=request.call_args.args[1]
            self.assertEqual(payload['messages'][1]['content'],'고려에 대해 알려 줘')
            self.assertEqual(payload['messages'][-1]['content'],'그 다음은?')

    def test_dialogue_controls_and_generic_voices(self):
        for phrase in ('대화 시작','대화 시작해 줘','대화하자'):
            self.assertEqual(core.dialogue_control(phrase),'start')
        for phrase in ('대화 종료','대기해','그만'):
            self.assertEqual(core.dialogue_control(phrase),'end')
        self.assertEqual(core.dialogue_control('마이크 꺼 줘'),'pause')
        self.assertIsNone(core.dialogue_control('대화 종료라는 뜻이 뭐야'))
        self.assertEqual(core.selected_ai_model('qwen3:4b-instruct'),'qwen3:4b-instruct')
        self.assertEqual(core.VOICE_PRESETS['밝고 경쾌한 여성'],'F2')
        self.assertTrue(set(core.VOICE_PRESETS.values()).issubset(core.NEURAL_VOICES))

    def test_flexible_app_language(self):
        for phrase,name in (
            ('혹시 크롬 좀 열어 줄 수 있을까','크롬'),
            ('그럼 일단 롤 게임을 먼저 켜 주라','롤'),
            ('지금 발로에 바로 들어가 줘','발로'),
            ('디스코드 앱을 다시 실행해 줄래요','디스코드'),
            ('부탁인데 카카오톡을 좀 띄워 주실 수 있나요','카카오톡'),
            ('켜 줘 크롬','크롬'),
            ('일단 네이버 사이트에 들어가 줘','네이버'),
        ):
            self.assertEqual(features.known_app_request(phrase),name,phrase)
        for phrase in ('롤 켜지 마','크롬을 여는 방법 알려 줘','크롬 열고 롤 켜 줘','디스코드라고 말해 줘'):
            self.assertIsNone(features.known_app_request(phrase),phrase)

    def test_flexible_builtin(self):
        self.assertEqual(core.flexible_builtin('혹시 지금 몇 시인지 알려 줄래'),'지금 몇 시야')
        self.assertEqual(core.flexible_builtin('오늘 날짜를 좀 알려 줘'),'오늘 날짜 알려 줘')
        self.assertEqual(core.flexible_builtin('소리를 조금 높여 주라'),'볼륨 올려 줘')
        self.assertIsNone(core.flexible_builtin('소리 키우지 마'))

    def test_ai_intent_is_bounded(self):
        phrase='크롬을 화면에서 사용할 수 있게 열어 줘'
        with patch.object(core,'ollama_open',return_value=io.BytesIO(b'{"message":{"content":"{\\"intent\\":\\"chrome\\"}"}}')) as request:
            self.assertEqual(core.intent_candidate(phrase,'qwen2.5:3b'),'크롬 열어 줘')
            self.assertEqual(request.call_args.args[1]['format'],'json')
        for result in ({'intent':'unknown'}, {'intent':'chrome','cmd':'other'}, ['chrome']):
            raw=json.dumps({'message':{'content':json.dumps(result)}}).encode()
            with patch.object(core,'ollama_open',return_value=io.BytesIO(raw)):
                self.assertIsNone(core.intent_candidate(phrase,'qwen2.5:3b'))
        with patch.object(core,'ollama_open') as request:
            self.assertIsNone(core.intent_candidate('크롬 켜지 말아 줘','qwen2.5:3b'))
            request.assert_not_called()

    def test_extended_recognition_models(self):
        self.assertIn('large-v3-turbo',core.SPEECH_MODELS)
        self.assertEqual(core.speech_model_candidates('large-v3-turbo'),('large-v3-turbo','small','base'))
        self.assertEqual(core.speech_model_candidates('large-v3-turbo',True),('small','base'))
        self.assertEqual(core.speech_model_candidates('invalid'),('small','base'))
        mode=core.speech_mode('balanced')
        self.assertIn('hotwords',core.speech_decode_options(mode,hotwords=True,samples=16000))
        for flags in ({'standby':True},{'conversation':True},{'confirmation':True}):
            self.assertNotIn('hotwords',core.speech_decode_options(mode,hotwords=True,samples=16000,**flags))
        self.assertEqual(core.speech_decode_options(mode,confirmation=True)['beam_size'],1)

    def test_repeated_wake(self):
        self.assertEqual(core.wake_command('헤이 아틀라스, 아틀라스, 타이머'), '타이머')
        self.assertIsNone(core.wake_command('오늘은 날씨가 좋다'))

    def test_timer(self):
        self.assertEqual(core.extra_command('30분 타이머 설정해 줘'), ('timer',1800))
        self.assertEqual(core.extra_command('타이머'), ('timer_help',''))

    def test_natural_app_requests(self):
        for text in ('크롬 좀 켜 줘','크롬을 좀 열어 줘','크롬 한번 실행해 봐','크롬 열어 줄래'):
            self.assertEqual(features.app_request(text),'크롬')
        self.assertIsNone(features.app_request('크롬 켜지 마'))
        self.assertEqual(core.correct_app('크로움'),'크롬')

    def test_natural_entry_requests(self):
        for phrase,name in (
            ('크롬에 들어가 줘','크롬'),
            ('크롬 켜 줘','크롬'),
            ('롤 들어가 줘','롤'),
            ('롤에 접속해 줘','롤'),
            ('발로 들어가 줘','발로'),
            ('발로 좀 켜 줘','발로'),
            ('발로에 들어가 줘','발로'),
            ('얼불춤 한번 틀어 줘','얼불춤'),
            ('디스코드 열어 줄 수 있어','디스코드'),
            ('유튜브에 들어가 줘','유튜브'),
            ('네이버로 들어가 줘','네이버'),
            ('프로그램 크롬 실행','크롬'),
        ):
            self.assertEqual(features.app_request(phrase),name,phrase)
        for phrase in ('롤 들어가지 마','발로 켜지 마','크롬에 접속하지 마','롤에 들어가는 방법 알려 줘'):
            self.assertIsNone(features.app_request(phrase),phrase)
        self.assertEqual(core.chrome_voice_intent('크롬에 들어가 줘'),'open')
        self.assertEqual(core.chrome_voice_intent('그럼 들어가 줘'),'confirm')

    def test_chrome_voice_confusions(self):
        for phrase in ('크롬','Chrome','크롬 켜 줘','그롬 좀 열어 줘','크럼 실행해 줘'):
            self.assertEqual(core.chrome_voice_intent(phrase),'open',phrase)
        for phrase in ('그럼','그럼 켜 줘','그럼 좀 열어 줘'):
            self.assertEqual(core.chrome_voice_intent(phrase),'confirm',phrase)
        for phrase in ('그럼 내일은 어때','크롬 켜지 마','크롬은 뭐야','그럼 날씨 알려 줘'):
            self.assertIsNone(core.chrome_voice_intent(phrase),phrase)
        self.assertEqual(core.correct_app('그럼'),'그럼')

    def test_app_verification(self):
        self.assertTrue(features.app_status('크롬',lambda:{'chrome.exe'}))
        self.assertFalse(features.app_status('크롬',lambda:{'notepad.exe'}))
        self.assertIsNone(features.app_status('unknown',lambda:set()))
        def failed(): raise OSError('unavailable')
        self.assertIsNone(features.app_status('크롬',failed))

    def test_app_matching_and_suggestions(self):
        apps=[('Google Chrome','app','chrome'),('Chrome','link','chrome.lnk'),('Discord','link','discord.lnk'),('PowerShell','link','bad.lnk')]
        self.assertEqual(features.match_app('크롬',apps)[0],'Google Chrome')
        self.assertIn('Discord',features.app_candidates('Discor',apps))
        self.assertEqual(features.launch_app('PowerShell',apps)[0],'blocked')
        self.assertEqual(features.launch_app('unknown',[],verify=False)[0],'missing')

    def test_launch_fallback(self):
        apps=[('League of Legends','app','riot-app'),('리그 오브 레전드','link','riot.lnk')]
        self.assertEqual(features.launch_routes('롤',apps)[0][1],'link')
        with patch.object(features,'standard_app',return_value=None), patch.object(features,'execute_launch_route',side_effect=[OSError('shortcut failed'),None]) as launch:
            self.assertEqual(features.launch_app('롤',apps,verify=False)[0],'requested')
            self.assertEqual(launch.call_count,2)
        with patch.object(features,'standard_app',return_value=None), patch.object(features,'execute_launch_route') as launch:
            self.assertEqual(features.launch_app('롤',apps,verify=False)[0],'requested')
            self.assertEqual(launch.call_count,1)
        with patch.object(features,'standard_app',return_value=None), patch.object(features,'execute_launch_route',side_effect=OSError('failed')):
            self.assertEqual(features.launch_app('롤',apps,verify=False)[0],'failed')

    def test_direct_launch_preferred(self):
        route=('Google Chrome','known_exe','chrome.exe')
        with patch.object(features,'standard_app',return_value=route), patch.object(features,'execute_launch_route') as launch:
            self.assertEqual(features.launch_app('크롬',[],verify=False)[0],'requested')
            launch.assert_called_once_with(route)
        self.assertEqual(features.app_request('아틀라스 크롬 열어 줄 수 있어'),'크롬')
        self.assertEqual(features.match_app('chrome',[('Google Chrome','app','chrome')])[0],'Google Chrome')

    def test_game_aliases(self):
        apps=[
            ('League of Legends','app','league'),
            ('리그 오브 레전드','link','league.lnk'),
            ('VALORANT','link','valorant.lnk'),
            ('A Dance of Fire and Ice','link','adofai.url'),
        ]
        for phrase,expected in (
            ('롤 켜 줘','League of Legends'),
            ('리그 오브 레전드 실행해 줘','League of Legends'),
            ('발로 좀 켜 줘','VALORANT'),
            ('발로란트 실행해 줘','VALORANT'),
            ('얼불춤 열어 줘','A Dance of Fire and Ice'),
            ('불과 얼음의 춤 실행해 줘','A Dance of Fire and Ice'),
            ('얼음과 불의 춤 켜 줘','A Dance of Fire and Ice'),
        ):
            name=features.app_request(phrase)
            self.assertIsNotNone(name,phrase)
            self.assertEqual(features.match_app(core.correct_app(name),apps)[0],expected)
        self.assertIsNone(features.app_request('롤 켜지 마'))
        self.assertIsNone(features.app_request('발로란트가 뭐야'))
        self.assertIsNone(features.match_app('롤',[('롤 설치','link','setup.lnk')]))
        self.assertIsNone(features.match_app('얼불춤',[]))

    def test_reference_request(self):
        self.assertEqual(features.reference_request('광합성 검색해서 알려 줘'),'광합성')
        self.assertEqual(features.reference_request('인터넷에서 고려에 대해 알려 줘'),'고려')
        self.assertEqual(features.reference_request('위키백과에서 미분을 검색해 줘'),'미분')
        self.assertEqual(features.reference_request('아무거나 검색해서 알려 줘'),'')
        self.assertIsNone(features.reference_request('구글에서 고려 검색해 줘'))
        self.assertIsNone(features.reference_request('오늘 날씨 알려 줘'))

    def test_reference_lookup(self):
        def fetch(url):
            self.assertTrue(url.startswith('https://ko.wikipedia.org/w/api.php?'))
            return {'query':{'pages':[{'title':'광합성','extract':'첫 문장. 두 번째 문장. 세 번째 문장.'}]}}
        excerpt,source=features.reference_lookup('광합성',fetch)
        self.assertEqual(excerpt,'첫 문장. 두 번째 문장.')
        self.assertTrue(source.startswith('https://ko.wikipedia.org/wiki/'))
        with self.assertRaises(ValueError):
            features.reference_lookup('unexpected',fetch)
        with self.assertRaises(ValueError):
            features.reference_lookup('광합성',lambda url:{'query':{'pages':[{'missing':True}]}})

    def test_preference_commands(self):
        self.assertEqual(core.preference_command('관심 과목은 한국사라고 기억해 줘'),('set',('subject','한국사')))
        self.assertEqual(core.preference_command('답변은 짧게 기억해 줘'),('set',('length','짧게')))
        self.assertEqual(core.preference_command('기본 공부 타이머는 50분 기억해 줘'),('set',('timer','50분')))
        self.assertEqual(core.preference_command('공부 타이머 켜 줘'),('timer',None))
        self.assertEqual(core.preference_command('기억 다 지워 줘'),('clear',None))
        self.assertEqual(core.preference_command('내 비밀번호는 1234 기억해 줘'),('unsupported',None))
        self.assertIsNone(core.preference_command('오늘 날씨 알려 줘'))

    def test_preference_storage(self):
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/'preferences.json'
            self.assertEqual(core.read_preferences(path),{})
            core.write_preferences(path,{'subject':'한국사','length':'짧게','secret':'private','timer':'invalid'})
            self.assertEqual(core.read_preferences(path),{'subject':'한국사','length':'짧게'})
            self.assertNotIn('private',path.read_text(encoding='utf-8'))
            core.write_preferences(path,{})
            self.assertFalse(path.exists())

    def test_preference_context(self):
        context=core.preference_context({'subject':'한국사','length':'짧게','examples':'예시 포함','other':'untrusted'})
        self.assertIn('한국사',context)
        self.assertIn('1~2문장',context)
        self.assertNotIn('untrusted',context)
        with patch.object(core,'ollama_open',return_value=io.BytesIO(b'{"message":{"content":"answer"}}')) as request:
            core.local_ai('question','gemma3:1b',[],{'length':'짧게'})
            system=request.call_args.args[1]['messages'][0]['content']
            self.assertIn(core.SYSTEM,system)
            self.assertIn('1~2문장',system)

    def test_speech_confidence(self):
        mode=core.speech_mode('balanced')
        self.assertTrue(core.speech_segment_usable(.82,-.4,mode))
        self.assertFalse(core.speech_segment_usable(.95,-1.2,mode))
        self.assertFalse(core.speech_segment_usable(.1,-2.0,mode))
        self.assertLess(mode['wake_silence'],mode['command_silence'])
        self.assertLess(core.speech_mode('fast')['command_beam'],core.speech_mode('precise')['command_beam'])

    def test_model_selection(self):
        self.assertEqual(core.selected_ai_model('gemma3:4b'), 'gemma3:4b')
        self.assertEqual(core.selected_ai_model('unexpected'), 'gemma3:1b')

    def test_local_models(self):
        with patch.object(core, 'ollama_open', return_value=io.BytesIO(b'{"models":[{"name":"gemma3:1b"}]}')):
            self.assertEqual(core.installed_ai_models(), {'gemma3:1b'})

    def test_invalid_model_does_not_connect(self):
        with patch.object(core, 'ollama_open') as request:
            with self.assertRaises(ValueError):
                core.local_ai('hello','unexpected',[])
            request.assert_not_called()

    def test_chat_keeps_short_history(self):
        history=[]
        for _ in range(8):
            with patch.object(core, 'ollama_open', return_value=io.BytesIO(b'{"message":{"content":"test answer"}}')) as request:
                self.assertEqual(core.local_ai('question','gemma3:1b',history),'test answer')
                self.assertEqual(request.call_args.args[0],'/api/chat')
        self.assertEqual(len(history),12)

    def test_model_pull(self):
        status=io.BytesIO(b'{"status":"downloading","total":100,"completed":50}\n{"status":"success"}\n')
        messages=[]
        with patch.object(core,'ollama_open',return_value=status), patch.object(core,'installed_ai_models',return_value={'gemma3:1b'}):
            self.assertTrue(core.pull_ai_model('gemma3:1b',messages.append,threading.Event()))
        self.assertIn('50%',messages[0])

if __name__ == '__main__':
    unittest.main()

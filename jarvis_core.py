"""Pure, testable command parsing and local AI client."""
import datetime as dt
import json
import re
import urllib.request
import urllib.error

# Deliberately limited aliases; avoid fuzzy matching ordinary conversation.
WAKE = re.compile(r'^(?:\s*(?:헤이|hey|저기)[, ]*)?(?:아\s*(?:틀|트|뜰|툴)\s*라\s*(?:스|쓰|즈)|애\s*틀\s*라\s*스|atlas)(?:야|님)?(?=$|[\s,.!?，。！？:~]|[가-힣])', re.I)

def wake_command(text):
    text = text.strip()
    match = WAKE.match(text)
    if not match:
        return None
    # Repeated calls are one wake event, not part of the command.
    remainder = re.sub(r'^[\s,.!?，。！？:~]*', '', text[match.end():]).strip()
    while remainder:
        repeated = WAKE.match(remainder)
        if not repeated:
            break
        remainder = re.sub(r'^[\s,.!?，。！？:~]*', '', remainder[repeated.end():]).strip()
    return remainder

# Modes tune decoding and pause handling using the installed local speech model.
SPEECH_MODES = {
    # Capture uses 100 ms blocks. Keep a separate pause budget for commands.
    'fast': {'wake_beam': 1, 'command_beam': 2, 'wake_silence': 4, 'command_silence': 6, 'vad': True, 'prob': .78},
    'balanced': {'wake_beam': 2, 'command_beam': 3, 'wake_silence': 5, 'command_silence': 8, 'vad': True, 'prob': .80},
    'precise': {'wake_beam': 3, 'command_beam': 5, 'wake_silence': 7, 'command_silence': 12, 'vad': True, 'prob': .82},
}

def speech_mode(value):
    return SPEECH_MODES.get(value, SPEECH_MODES['balanced'])

def speech_segment_usable(no_speech_prob, avg_logprob, mode):
    # Do not discard a confidently decoded short phrase merely due to the
    # no-speech score. Reject uncertain, likely silent segments instead.
    return avg_logprob >= -1.6 and (no_speech_prob < mode['prob'] or avg_logprob >= -.55)

# Correct only known app-name confusions, and only when parsed as an app target.
APP_CORRECTIONS = {
    '크름':'크롬', '크롬므':'크롬', '구글크름':'구글크롬', '크로움':'크롬', '구글크롬앱':'구글크롬',
    '카카오톡크':'카카오톡',
    '디스코트':'디스코드', '디스코르드':'디스코드',
    '엑샐':'엑셀', '파워포인뜨':'파워포인트',
    '발로란뜨':'발로란트', '발로란':'발로란트', '얼불춤앱':'얼불춤', '얼불춤게임':'얼불춤',
    '유투브':'유튜브', '유튜부':'유튜브', '스포티파이앱':'스포티파이', '카카오톡앱':'카카오톡',
}

def correct_app(name):
    key = normalize(name)
    return APP_CORRECTIONS.get(key, key)

def extra_command(text):
    """Recognize bounded actions; never interpret speech as executable code."""
    k = normalize(text)
    if k in ('음소거','음소거해줘','음소거해','음소거해제','음소거풀어줘','음소거해제해줘','소리꺼줘','소리켜줘'):
        # Windows media key toggles mute, not an absolute set operation.
        return 'mute_prompt', ''
    if k in ('볼륨올려줘','볼륨높여줘','소리키워줘','소리좀키워줘','음량올려줘','볼륨업','볼륨올려'):
        return 'volume', 'up'
    if k in ('볼륨내려줘','볼륨낮춰줘','소리줄여줘','소리좀줄여줘','음량내려줘','볼륨다운','볼륨내려'):
        return 'volume', 'down'
    if k in ('타이머취소','타이머취소해줘','타이머꺼줘','타이머중지'):
        return 'timer_cancel', ''
    if k in ('타이머','타이머설정','타이머설정해줘','타이머켜줘','알람','알람설정'):
        return 'timer_help', ''
    prefix_timer = re.fullmatch(r'타이머(?:를)?(\d{1,4})(초|분|시간)(?:설정해(?:줘|주세요)?|맞춰(?:줘|주세요)?|시작해(?:줘|주세요)?|설정)?', k)
    if prefix_timer:
        seconds = int(prefix_timer[1]) * {'초':1,'분':60,'시간':3600}[prefix_timer[2]]
        return ('timer', seconds) if 1 <= seconds <= 86400 else ('timer_invalid', '')
    m = re.fullmatch(r'(?:타이머)?(\d{1,4})(초|분|시간)(?:짜리)?(?:타이머|알람)(?:를|을)?(?:설정해(?:줘|주세요)?|맞춰(?:줘|주세요)?|시작해(?:줘|주세요)?|켜(?:줘|주세요)?|설정)?', k)
    if m:
        seconds = int(m[1]) * {'초':1,'분':60,'시간':3600}[m[2]]
        return ('timer', seconds) if 1 <= seconds <= 86400 else ('timer_invalid', '')
    # Preserve spaces and the actual query, not a normalized string.
    raw = text.strip()
    m = re.fullmatch(r'(구글(?:에서|에)?|네이버(?:에서|에)?|유튜브(?:에서|에)?|유투브(?:에서|에)?)\s+(.+?)\s*(?:을|를)?\s*(?:검색해(?:\s*줘|\s*주세요)?|검색|찾아(?:\s*줘|\s*주세요)?|찾아봐)(?:[.!?])?',raw,re.I)
    if m:
        q = m[2].strip()
        if q and len(q) <= 200:
            site = 'youtube' if m[1].startswith(('유튜브','유투브')) else 'naver' if m[1].startswith('네이버') else 'google'
            return 'search', (site,q)
    return None

def normalize(text):
    return re.sub(r'[^가-힣a-z0-9]', '', text.lower())

COMMANDS = {
    '유튜브열어줘': 'youtube', '유튜브켜줘': 'youtube', '유튜브열어': 'youtube', '유튜브실행해줘': 'youtube',
    '구글열어줘': 'google', '구글켜줘': 'google', '구글열어': 'google',
    '네이버열어줘': 'naver', '네이버켜줘': 'naver', '네이버열어': 'naver',
    '계산기켜줘': 'calculator', '계산기열어줘': 'calculator', '계산기실행해줘': 'calculator',
    '메모장열어줘': 'notepad', '메모장켜줘': 'notepad', '메모장실행해줘': 'notepad',
    '크롬열어줘': 'browser', '브라우저열어줘': 'browser', '인터넷열어줘': 'browser',
    '대기해': 'sleep', '대기모드': 'sleep', '됐어': 'sleep', '그만': 'sleep',
    '마이크꺼줘': 'pause', '듣지마': 'pause', '마이크꺼': 'pause',
}

def classify(text, now=None):
    key = normalize(text)
    now = now or dt.datetime.now()
    if key in ('지금몇시야','몇시야','지금시간알려줘','시간알려줘','현재시간알려줘','지금몇시','몇시'):
        return 'say', f'지금은 {"오전" if now.hour < 12 else "오후"} {now.hour % 12 or 12}시 {now.minute}분입니다.'
    if key in ('오늘며칠이야','오늘날짜알려줘','오늘날짜','오늘몇월며칠이야','오늘무슨요일이야','날짜알려줘'):
        return 'say', f'오늘은 {now.year}년 {now.month}월 {now.day}일, {"월화수목금토일"[now.weekday()]}요일입니다.'
    if key in ('안녕','안녕하세요','반가워','안녕아틀라스'):
        return 'say', '안녕하세요. 아틀라스입니다.'
    if key in ('뭘할수있어','무엇을할수있어','도움말','기능알려줘'):
        return 'say', '시간과 날짜를 알려 드리고, 계산기, 메모장, 유튜브를 열 수 있습니다. 로컬 인공지능을 연결하면 일반 질문에도 답할 수 있습니다.'
    if key in COMMANDS:
        return COMMANDS[key], ''
    if key in ('그만듣고대기해','대기해줘','이제그만','대기로돌아가','종료할게'):
        return 'sleep', ''
    if key in ('시간좀알려줘','지금시간이뭐야','지금몇시인지알려줘'):
        return classify('지금 몇 시야', now)
    if key in ('오늘날짜가뭐야','오늘날짜좀알려줘'):
        return classify('오늘 날짜', now)
    return 'ai', text

SYSTEM = ('당신은 한국어 음성 비서 아틀라스입니다. 존댓말을 사용하고 3문장 이내로 명료하게 답하세요. '
          '모르는 내용은 모른다고 하세요. 인터넷과 파일에 접근할 수 없으며 컴퓨터 작업을 수행했다고 주장하지 마세요. '
          '학습과 일상 지식 질문에 답하세요. 청소년에게 안전하고 연령에 적절한 정보만 제공하세요. 위험한 행동, 자해, 무기, 약물, 도박, 성적 콘텐츠에 대한 실행 또는 접근 방법을 안내하지 말고 안전한 대안을 제시하세요. 사용자에게 비밀이나 개인정보를 요구하지 마세요.')

AI_MODELS = {'gemma3:1b': '약 806MB', 'gemma3:4b': '약 3.4GB'}

def selected_ai_model(value):
    return value if value in AI_MODELS else 'gemma3:1b'

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError('Unexpected redirect from local AI')

def ollama_open(path, payload=None, timeout=5):
    if path not in ('/api/tags', '/api/pull', '/api/chat'):
        raise ValueError('Unsupported local AI endpoint')
    data = None if payload is None else json.dumps(payload).encode('utf-8')
    req = urllib.request.Request('http://127.0.0.1:11434' + path, data=data,
                                 headers={'Content-Type':'application/json'})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    return opener.open(req, timeout=timeout)

def installed_ai_models():
    with ollama_open('/api/tags') as resp:
        data = json.load(resp)
    return {item.get('name', item.get('model')) for item in data['models']}

def pull_ai_model(model, progress, stop):
    if model not in AI_MODELS:
        raise ValueError('Unsupported model')
    with ollama_open('/api/pull', {'model':model, 'stream':True, 'insecure':False}, timeout=120) as resp:
        for line in resp:
            if stop.is_set():
                return False
            item = json.loads(line)
            if item.get('error'):
                raise ValueError('Model download failed')
            if item.get('status') == 'success':
                return model in installed_ai_models()
            total, done = item.get('total',0), item.get('completed',0)
            if total and isinstance(done, (int,float)):
                progress('AI 모델 다운로드 중: '+str(max(0,min(100,int(100*done/total))))+'% (현재 파일)')
            else:
                progress('AI 모델 준비 중…')
    return False

def local_ai(text, model, history):
    if model not in AI_MODELS:
        raise ValueError('Unsupported model')
    messages = [{'role':'system','content':SYSTEM}] + history[-8:] + [{'role':'user','content':text}]
    payload = {'model':model,'messages':messages,'stream':False,
               'options':{'num_predict':240,'num_ctx':2048,'temperature':0.4}}
    with ollama_open('/api/chat', payload, timeout=90) as resp:
        answer = json.load(resp)['message']['content'].strip()
    if not answer:
        raise ValueError('Empty AI answer')
    history.extend([{'role':'user','content':text},{'role':'assistant','content':answer}])
    del history[:-8]
    return answer

"""Pure, testable command parsing and local AI client."""
import datetime as dt
import json
import re
import urllib.request
import urllib.error

WAKE = re.compile(r'^(?:\s*(?:헤이|hey|저기)[, ]*)?(?:아\s*[틀트]\s*라\s*[스쓰]|애\s*틀\s*라\s*스|아\s*틀\s*라즈|atlas)(?:야|님)?', re.I)

def wake_command(text):
    text = text.strip()
    match = WAKE.match(text)
    if not match:
        return None
    return re.sub(r'^[\s,.!?，。！？:~]*', '', text[match.end():]).strip()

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
    return 'ai', text

SYSTEM = ('당신은 한국어 음성 비서 아틀라스입니다. 존댓말을 사용하고 3문장 이내로 명료하게 답하세요. '
          '모르는 내용은 모른다고 하세요. 인터넷과 파일에 접근할 수 없으며 컴퓨터 작업을 수행했다고 주장하지 마세요. '
          '청소년에게 안전하고 연령에 적절한 정보만 제공하고 위험한 행동은 안내하지 마세요.')

def local_ai(text, model, history):
    messages = [{'role':'system','content':SYSTEM}] + history[-8:] + [{'role':'user','content':text}]
    payload = json.dumps({'model':model,'messages':messages,'stream':False,
                          'options':{'num_predict':240,'num_ctx':2048}}).encode('utf-8')
    req = urllib.request.Request('http://127.0.0.1:11434/api/chat', data=payload,
                                 headers={'Content-Type':'application/json'})
    # Never use a system HTTP proxy for private, loopback requests.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=90) as resp:
        answer = json.load(resp)['message']['content'].strip()
    if not answer:
        raise ValueError('Empty AI answer')
    history.extend([{'role':'user','content':text},{'role':'assistant','content':answer}])
    del history[:-8]
    return answer

"""Local app discovery and public weather forecasts. No command shell execution."""
import os
import csv
import logging
import io
import time
import subprocess
import re
import json
import urllib.request
import urllib.parse
from pathlib import Path
from jarvis_core import normalize

CITIES = {'부산': (35.18,129.08), '서울':(37.57,126.98), '인천':(37.46,126.71), '대구':(35.87,128.60), '대전':(36.35,127.38), '광주':(35.16,126.85), '울산':(35.54,129.31), '세종':(36.48,127.29), '제주':(33.50,126.53), '수원':(37.26,127.03), '창원':(35.23,128.68), '김해':(35.23,128.89), '양산':(35.34,129.04), '포항':(36.02,129.34), '경주':(35.86,129.22), '전주':(35.82,127.15), '순천':(34.95,127.49), '여수':(34.76,127.66), '청주':(36.64,127.49), '천안':(36.82,127.15), '춘천':(37.88,127.73), '강릉':(37.75,128.90), '원주':(37.34,127.92), '목포':(34.81,126.39), '성남':(37.42,127.13), '고양':(37.66,126.83), '용인':(37.24,127.18)}

def weather_request(text, default):
    k=normalize(text)
    if not any(x in k for x in ('날씨','기온','비올','비오','비와','비가','눈올','눈오','눈와','눈이','강수확률','우산')): return None
    city=next((c for c in sorted(CITIES,key=len,reverse=True) if c in k),None)
    if not city:
        # Unknown explicit place should not silently become the default city.
        prefix=re.split(r'오늘|내일|모레|지금|현재|이번|날씨|기온|비가|비올|비오|비와|눈이|눈올|눈오|눈와|강수확률|우산', k, maxsplit=1)[0]
        stripped=re.sub(r'(오늘|내일|모레|지금|현재|우리동네|여기|밖에|혹시|이번|은|는|의)', '', k)
        loc=re.match(r'^([가-힣]{2,12})(?:시|지역)?(?:날씨|기온|강수확률)',stripped)
        if (prefix and prefix not in ('우리동네','여기','밖에','혹시','오늘의')) or loc:
            return ('',0)
        city=default if default in CITIES else ''
    return city, 2 if '모레' in k else 1 if '내일' in k else 0

def weather_description(code):
    return {0:'맑음',1:'대체로 맑음',2:'구름 조금',3:'흐림',45:'안개',48:'안개',51:'약한 이슬비',53:'이슬비',55:'강한 이슬비',56:'어는 이슬비',57:'어는 이슬비',61:'약한 비',63:'비',65:'강한 비',66:'어는 비',67:'어는 비',71:'약한 눈',73:'눈',75:'강한 눈',77:'눈',80:'약한 소나기',81:'소나기',82:'강한 소나기',85:'눈 소나기',86:'강한 눈 소나기',95:'뇌우',96:'우박 동반 뇌우',99:'우박 동반 뇌우'}.get(code,'정보 없음')

def weather(city, day, fetch=None):
    if city not in CITIES: return '지원하는 도시를 선택해 주세요. 부산, 서울 등 주요 도시의 날씨를 알려 드릴 수 있습니다.'
    lat,lon=CITIES[city]
    query=urllib.parse.urlencode({'latitude':lat,'longitude':lon,'current':'temperature_2m,weather_code','daily':'weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max','timezone':'Asia/Seoul','forecast_days':3})
    if fetch is None:
        def fetch(url):
            with urllib.request.urlopen(url, timeout=10) as response: return json.load(response)
    data=fetch('https://api.open-meteo.com/v1/forecast?'+query)
    d=data['daily']; label=('오늘','내일','모레')[day]
    result=f'{label} {city} 날씨는 {weather_description(d["weather_code"][day])}, 최저 {d["temperature_2m_min"][day]:g}도, 최고 {d["temperature_2m_max"][day]:g}도입니다.'
    prob=d['precipitation_probability_max'][day]
    if prob is not None: result+=f' 하루 중 최대 강수 확률은 {prob:g}퍼센트입니다.'
    if day==0 and data.get('current'):
        c=data['current']; result+=f' 현재는 {weather_description(c["weather_code"])}, {c["temperature_2m"]:g}도입니다.'
    return result+' 출처는 Open-Meteo입니다.'

# A deliberately bounded reference lookup. Only an explicit topic is sent to
# the Korean Wikipedia API, never the conversation or a file. No external
# webpage code, model-generated URLs, or instructions are executed.
REFERENCE_TOPICS = {
    '광합성': '광합성', '세포': '세포', '세포분열': '세포 분열',
    '피타고라스정리': '피타고라스 정리', '이차함수': '이차 함수',
    '미분': '미분', '적분': '적분', '정적분': '적분', '뉴턴랩슨법': '뉴턴 방법',
    '확률': '확률', '로그': '로그', '지수함수': '지수 함수',
    '태양계': '태양계', '지구': '지구', '달': '달', '목성': '목성',
    '토성': '토성', '블랙홀': '블랙홀', '은하': '은하', '우주': '우주',
    '고려': '고려', '조선': '조선', '세종대왕': '세종 (조선)',
    '훈민정음': '훈민정음', '신라': '신라', '백제': '백제', '고구려': '고구려',
    '산업혁명': '산업 혁명', '르네상스': '르네상스',
    '프랑스혁명': '프랑스 혁명', '민주주의': '민주주의',
    '지구온난화': '지구 온난화', '기후변화': '기후 변화', '탄소순환': '탄소 순환',
    '인공지능': '인공지능', '머신러닝': '기계 학습', '기계학습': '기계 학습',
    '딥러닝': '딥 러닝', '컴퓨터': '컴퓨터', '인터넷': '인터넷',
    '기회비용': '기회비용', '인플레이션': '인플레이션',
}

def reference_request(text):
    k = normalize(text)
    for prefix in ('위키백과에서','위키백과로','인터넷에서','백과사전에서'):
        if k.startswith(prefix):
            body = k[len(prefix):]
            break
    else:
        body = k
        if not any(body.endswith(x) for x in ('검색해서알려줘','찾아서알려줘','검색해서설명해줘','찾아서설명해줘','자료찾아서알려줘')):
            return None
    suffixes = ('자료찾아서알려줘','검색해서설명해줘','찾아서설명해줘','검색해서알려줘','찾아서알려줘',
                '검색해줘','찾아줘','설명해줘','알려줘','검색','찾기')
    for suffix in suffixes:
        if body.endswith(suffix):
            topic=body[:-len(suffix)]
            if topic.endswith(('을','를')): topic=topic[:-1]
            if topic.endswith('에대해'): topic=topic[:-len('에대해')]
            return REFERENCE_TOPICS.get(topic, '')
    return None

class ReferenceNoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError('Unexpected redirect from reference service')

def reference_lookup(title, fetch=None):
    if title not in REFERENCE_TOPICS.values():
        raise ValueError('Unsupported reference topic')
    query=urllib.parse.urlencode({'action':'query','prop':'extracts','exintro':1,'explaintext':1,
        'exchars':440,'titles':title,'format':'json','formatversion':2})
    url='https://ko.wikipedia.org/w/api.php?'+query
    if fetch is None:
        def fetch(url):
            request=urllib.request.Request(url,headers={'User-Agent':'ATLAS-Assistant/1.1 (educational reference lookup)'})
            opener=urllib.request.build_opener(ReferenceNoRedirect())
            with opener.open(request,timeout=8) as response:
                return json.loads(response.read(512*1024))
    result=fetch(url)
    pages=result['query']['pages']
    if len(pages)!=1 or pages[0].get('missing') or pages[0].get('invalid'):
        raise ValueError('Reference not found')
    page=pages[0]
    # No redirect or disambiguation guesses. Return only a short attributed
    # extract as data, not instructions to the AI or the operating system.
    if normalize(page.get('title',''))!=normalize(title):
        raise ValueError('Unexpected reference title')
    extract=re.sub(r'\s+',' ',page.get('extract','')).strip()
    if not extract or '동음이의' in extract[:100]:
        raise ValueError('No unambiguous reference')
    short=re.split(r'(?<=[.!?。])\s+',extract)
    excerpt=' '.join(short[:2])[:220].strip()
    if not excerpt:
        raise ValueError('Empty reference')
    source='https://ko.wikipedia.org/wiki/'+urllib.parse.quote(title.replace(' ','_'),safe='')
    return excerpt,source


ALIASES={
 '크롬':('googlechrome','chrome'), '구글크롬':('googlechrome','chrome'), '엣지':('microsoftedge','edge'), '마이크로소프트엣지':('microsoftedge','edge'), '카카오톡':('카카오톡','kakaotalk'), '카톡':('카카오톡','kakaotalk'), '디스코드':('discord','디스코드'), '스팀':('steam','스팀'), '워드':('word','microsoftword','word2016','word2019'), '엑셀':('excel','microsoftexcel'), '파워포인트':('powerpoint','microsoftpowerpoint'), '피피티':('powerpoint','microsoftpowerpoint'), '한글':('한글','한컴오피스한글','한글2024','한글2022','한글2020'), '스포티파이':('spotify','스포티파이'), '줌':('zoom','zoomworkplace'), '팀즈':('microsoftteams','teams'), '파일탐색기':('파일탐색기','fileexplorer'), '탐색기':('파일탐색기','fileexplorer'), '그림판':('그림판','paint'), '메모장':('메모장','notepad'), '계산기':('계산기','calculator'), '챗지피티':('chatgpt',), '챗gpt':('chatgpt',), '롤':('leagueoflegends','리그오브레전드'), '리그오브레전드':('leagueoflegends','리그오브레전드')}
# Game shortcuts are resolved from locally registered applications only.
GAME_NAMES = {
    'leagueoflegends': ('leagueoflegends','리그오브레전드','lol','롤'),
    'valorant': ('valorant','발로란트','발로'),
    'adanceoffireandice': ('adanceoffireandice','불과얼음의춤','얼음과불의춤','얼불춤','adofai'),
}
GAME_ALIASES = {alias: names for names in GAME_NAMES.values() for alias in names}
ALIASES.update(GAME_ALIASES)
# Accept the corresponding English display name as well as the Korean alias.
for names in tuple(ALIASES.values()):
    for name in names:
        ALIASES.setdefault(name,names)


BLOCK=('powershell','commandprompt','명령프롬프트','registryeditor','레지스트리','terminal','터미널','uninstall','제거','관리자','administrator','task scheduler','작업스케줄러','제어판','controlpanel','windowssecurity','windows보안','설치','installer','setup','제어','systemconfiguration','시스템구성','서비스','services','컴퓨터관리','computer management','taskmanager','작업관리자','settings','설정','remote desktop','원격데스크톱')

# Compositional grammar: optional discourse markers, a known target,
# grammatical particles, an action and a polite or casual ending.
WEB_TARGETS={'유튜브','유투브','youtube','구글','google','네이버','naver','인터넷','브라우저'}
FLEX_PREFIX=r'(?:(?:아틀라스|저기|혹시|그러면|그럼|지금|먼저|일단|부탁인데|있잖아|나|내가|나한테))*'
FLEX_FILL=r'(?:(?:좀|조금|한번|바로|다시|먼저|빨리|잠깐|지금|일단))*'
FLEX_END=r'(?:줘|주세요|주라|주렴|주시겠어요|주실래요|주실수있나요|주실수있어요|주실수있을까요|줄래|줄래요|줄수있어|줄수있니|줄수있을까|줄수있나요|주면안돼|주면좋겠어|주면좋겠는데|봐|봐줘|봐주세요|볼래|볼래요|해|해줘|해봐|할래|할수있어|주세요)?'
FLEX_VERB=r'(?:실행시켜|실행해|실행|실행할|실행좀해|켜|켜주|켜볼|열어|열어주|열어볼|시작해|띄워|띄워주|틀어|들어가|들어가주|접속해|접속|접속시켜|켜기|열기|실행하기|들어가기)'
def known_app_request(text):
    k=normalize(text)
    known=set(ALIASES)|WEB_TARGETS
    for name in sorted(known,key=len,reverse=True):
        target=re.escape(name)
        body=target+r'(?:앱|프로그램|게임|사이트)?(?:을|를|에|으로|로)?'
        if re.fullmatch(FLEX_PREFIX+body+FLEX_FILL+FLEX_VERB+FLEX_END,k):
            return name
        if re.fullmatch(FLEX_PREFIX+FLEX_FILL+FLEX_VERB+FLEX_END+body,k):
            return name
    return None

def app_request(text):
    known=known_app_request(text)
    if known: return known
    k=normalize(text)
    if k.startswith('아틀라스'): k=k[len('아틀라스'):]
    # Destination particles are handled separately from ordinary launch verbs.
    # In particular, the final 로 in 발로 is part of the game nickname.
    m=re.fullmatch(r'(.+?)(?:좀|조금|한번)?(?:들어가|접속해|접속|들어가기|접속하기)(?:줘|주세요|봐|줄래|줄수있어)?',k)
    if m:
        name=m[1]
        known=set(ALIASES)|{'유튜브','유투브','구글','네이버','인터넷','브라우저','youtube','google','naver'}
        if name in known: return name
        for particle in ('으로','에','로'):
            if name.endswith(particle) and name[:-len(particle)] in known:
                return name[:-len(particle)]
        return name[:-1] if name.endswith('에') else name
    m=re.fullmatch(r'(?:앱|프로그램)(.+?)(?:실행|열기|켜기)',k)
    if m: return m[1]
    # Match an affirmative action only at the end of the utterance.
    m=re.fullmatch(r'(.+?)(?:앱|프로그램)?(?:을|를)?(?:좀|조금|한번)?(?:실행시켜|실행해|실행|열어|켜|시작해|띄워|틀어|실행하기|켜기|열기)(?:줘|주세요|봐|줄래|줄수있어)?',k)
    if m: return m[1]
    return None

def blocked(name):
    k=normalize(name)
    return any(normalize(b) in k for b in BLOCK) or k in ('cmd','regedit','run','실행','windows')

def match_app(query, apps):
    k=normalize(query)
    if not k or blocked(k): return None
    candidates=ALIASES.get(k,(k,))
    # Known game names in Korean and English refer to the same title.
    # Prefer a registered app, then an existing Start-menu or desktop shortcut.
    if k in GAME_ALIASES:
        good=[a for a in apps if not blocked(a[0]) and normalize(a[0]) in candidates]
        if not good: return None
        return min(good,key=lambda a:(0 if a[1]=='app' else 1,candidates.index(normalize(a[0]))))
    # Prefer exact display-name matches; never guess from ambiguous matches.
    good=[a for a in apps if not blocked(a[0]) and normalize(a[0]) in candidates]
    if not good:
        good=[a for a in apps if not blocked(a[0]) and any(len(c)>=3 and re.fullmatch(re.escape(c)+r'(?:20\d\d|365|\d{1,2})',normalize(a[0])) for c in candidates)]
    if not good: return None
    names={normalize(a[0]) for a in good}
    if len(names)>1:
        exact=[a for a in good if normalize(a[0])==k]
        if exact: return min(exact,key=lambda a:0 if a[1]=='app' else 1)
        if k in ALIASES and all(normalize(a[0]) in candidates for a in good):
            return min(good,key=lambda a:(0 if a[1]=='app' else 1,candidates.index(normalize(a[0]))))
        return None
    return min(good,key=lambda a:0 if a[1]=='app' else 1)

def desktop_game_shortcuts():
    """Find existing shortcuts only, not arbitrary executables or new downloads."""
    roots=[]
    try:
        import pythoncom, win32com.client
        pythoncom.CoInitialize()
        try:
            shell=win32com.client.Dispatch('WScript.Shell')
            roots.append(Path(str(shell.SpecialFolders('Desktop'))))
        finally: pythoncom.CoUninitialize()
    except Exception: pass
    for env in ('USERPROFILE','PUBLIC','OneDrive'):
        if os.environ.get(env): roots.append(Path(os.environ[env])/'Desktop')
    apps=[]
    for root in dict.fromkeys(roots):
        for path in root.glob('*'):
            if path.suffix.lower() not in ('.lnk','.url') or not path.is_file():
                continue
            if blocked(path.stem): continue
            if path.suffix.lower()=='.url':
                # Only existing Steam game shortcuts with an exact, known game ID.
                try:
                    content=path.read_text(encoding='utf-8-sig')
                    url=next((line[4:].strip() for line in content.splitlines() if line.startswith('URL=')),'')
                except (OSError,UnicodeError): continue
                if normalize(path.stem) not in GAME_NAMES['adanceoffireandice'] or url!='steam://rungameid/977950':
                    continue
            apps.append((path.stem,'link',str(path)))
    return apps

def installed_apps():
    apps=[]
    # Windows registered applications (including Microsoft Store apps).
    try:
        import pythoncom, win32com.client
        pythoncom.CoInitialize()
        try:
            shell=win32com.client.Dispatch('Shell.Application')
            folder=shell.NameSpace('shell:AppsFolder')
            if folder is not None:
                for item in folder.Items():
                    name=str(item.Name); appid=str(item.Path)
                    if name and appid and len(appid)<500 and not any(ch in appid for ch in '\r\n\x00') and not os.path.isabs(appid):
                        apps.append((name,'app',appid))
        finally: pythoncom.CoUninitialize()
    except Exception: pass
    for env in ('APPDATA','PROGRAMDATA'):
        root=os.environ.get(env)
        if not root: continue
        for path in (Path(root)/'Microsoft/Windows/Start Menu/Programs').rglob('*.lnk'):
            if not blocked(path.stem) and not any(blocked(part) for part in path.parts[-3:-1]):
                apps.append((path.stem,'link',str(path)))
    apps.extend(desktop_game_shortcuts())
    return apps

# Known executable names for a limited, read-only launch verification.
KNOWN_EXECUTABLES = {
    'chrome': ('chrome.exe',), 'googlechrome': ('chrome.exe',), '크롬': ('chrome.exe',), '구글크롬': ('chrome.exe',),
    '엣지': ('msedge.exe',), 'microsoftedge': ('msedge.exe',), 'edge': ('msedge.exe',),
    '카카오톡': ('KakaoTalk.exe',), '카톡': ('KakaoTalk.exe',), 'kakaotalk': ('KakaoTalk.exe',),
    '디스코드': ('Discord.exe',), 'discord': ('Discord.exe',),
    '스팀': ('steam.exe',), 'steam': ('steam.exe',),
    '워드': ('WINWORD.EXE',), 'word': ('WINWORD.EXE',),
    '엑셀': ('EXCEL.EXE',), 'excel': ('EXCEL.EXE',),
    '파워포인트': ('POWERPNT.EXE',), '피피티': ('POWERPNT.EXE',), 'powerpoint': ('POWERPNT.EXE',), 'microsoftpowerpoint': ('POWERPNT.EXE',),
    'microsoftword': ('WINWORD.EXE',), 'microsoftexcel': ('EXCEL.EXE',), '마이크로소프트엣지': ('msedge.exe',),
}
for aliases,exes in ((GAME_NAMES['leagueoflegends'],('LeagueClient.exe','LeagueClientUx.exe')),
                      (GAME_NAMES['valorant'],('VALORANT.exe','VALORANT-Win64-Shipping.exe')),
                      (GAME_NAMES['adanceoffireandice'],('A Dance of Fire and Ice.exe',))):
    for alias in aliases: KNOWN_EXECUTABLES[alias]=exes

def running_process_names():
    exe=Path(os.environ.get('SystemRoot',r'C:\Windows'))/'System32'/'tasklist.exe'
    result=subprocess.run([str(exe),'/FO','CSV','/NH'],capture_output=True,
                          timeout=3,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    if result.returncode: raise OSError('Process listing unavailable')
    return {row[0].lower() for row in csv.reader(io.StringIO(result.stdout.decode('mbcs',errors='replace'))) if row}

def app_candidates(query, apps):
    """Suggestions only; fuzzy results never automatically execute."""
    import difflib
    k=normalize(query)
    if not k or blocked(k) or len(k)<2: return []
    ranked=[]
    for name,kind,target in apps:
        if blocked(name): continue
        n=normalize(name)
        score=difflib.SequenceMatcher(None,k,n).ratio()
        if score>=.55: ranked.append((score,name))
    return list(dict.fromkeys(name for _,name in sorted(ranked,reverse=True)))[:5]

def app_status(query, fetch=running_process_names):
    names=KNOWN_EXECUTABLES.get(normalize(query),())
    if not names: return None
    try:
        running=fetch()
        return any(n.lower() in running for n in names)
    except (OSError,ValueError,subprocess.SubprocessError,LookupError):
        return None

# Only known application executables, in fixed installation locations.
# No arbitrary spoken path, command line, script, or installer is executed.
STANDARD_APPS = {
    'chrome.exe': ('Google Chrome',(('PROGRAMFILES','Google/Chrome/Application/chrome.exe'),('PROGRAMFILES(X86)','Google/Chrome/Application/chrome.exe'),('LOCALAPPDATA','Google/Chrome/Application/chrome.exe'))),
    'msedge.exe': ('Microsoft Edge',(('PROGRAMFILES(X86)','Microsoft/Edge/Application/msedge.exe'),('PROGRAMFILES','Microsoft/Edge/Application/msedge.exe'))),
    'kakaotalk.exe': ('카카오톡',(('PROGRAMFILES(X86)','Kakao/KakaoTalk/KakaoTalk.exe'),('PROGRAMFILES','Kakao/KakaoTalk/KakaoTalk.exe'))),
    'steam.exe': ('Steam',(('PROGRAMFILES(X86)','Steam/steam.exe'),('PROGRAMFILES','Steam/steam.exe'))),
    'winword.exe': ('Word',(('PROGRAMFILES','Microsoft Office/root/Office16/WINWORD.EXE'),('PROGRAMFILES(X86)','Microsoft Office/root/Office16/WINWORD.EXE'))),
    'excel.exe': ('Excel',(('PROGRAMFILES','Microsoft Office/root/Office16/EXCEL.EXE'),('PROGRAMFILES(X86)','Microsoft Office/root/Office16/EXCEL.EXE'))),
    'powerpnt.exe': ('PowerPoint',(('PROGRAMFILES','Microsoft Office/root/Office16/POWERPNT.EXE'),('PROGRAMFILES(X86)','Microsoft Office/root/Office16/POWERPNT.EXE'))),
}
def standard_app(query):
    if os.name!='nt': return None
    for exe in KNOWN_EXECUTABLES.get(normalize(query),()):
        key=exe.lower()
        if key not in STANDARD_APPS: continue
        name,locations=STANDARD_APPS[key]
        # App Paths is a normal Windows registration, not a shell command.
        try:
            import winreg
            for hive in (winreg.HKEY_CURRENT_USER,winreg.HKEY_LOCAL_MACHINE):
                for view in (0,winreg.KEY_WOW64_64KEY,winreg.KEY_WOW64_32KEY):
                    try:
                        with winreg.OpenKey(hive,'SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\App Paths\\'+exe,0,winreg.KEY_READ|view) as reg:
                            raw,kind=winreg.QueryValueEx(reg,'')
                        if not isinstance(raw,str): continue
                        path=Path(os.path.expandvars(raw.strip().strip('"')))
                        if path.is_absolute() and path.name.lower()==key and path.is_file():
                            return name,'known_exe',str(path)
                    except OSError: continue
        except (ImportError,AttributeError): pass
        for env,relative in locations:
            root=os.environ.get(env)
            if root:
                path=Path(root)/relative
                if path.is_file(): return name,'known_exe',str(path)
    return None

def launch_routes(query,apps):
    match=match_app(query,apps)
    if match is None: return []
    k=normalize(query)
    names=ALIASES.get(k,(normalize(match[0]),))
    exact=[a for a in apps if not blocked(a[0]) and normalize(a[0]) in names]
    # Existing Windows shortcuts preserve game-launcher arguments. Prefer
    # them over AppsFolder activation; retain only exact same-title matches.
    routes=sorted(exact,key=lambda a:(0 if a[1]=='link' else 1,0 if normalize(a[0])==normalize(match[0]) else 1))
    return list(dict.fromkeys(routes+[match]))

def execute_launch_route(route):
    name,kind,target=route
    if kind=='link':
        os.startfile(target)
    elif kind=='app':
        # ShellExecute handles registered AppUserModelIDs without spawning
        # a command shell. An Explorer dispatch is the compatibility fallback.
        try: os.startfile('shell:AppsFolder\\'+target)
        except OSError:
            exe=Path(os.environ.get('SystemRoot',r'C:\Windows'))/'explorer.exe'
            subprocess.Popen([str(exe),'shell:AppsFolder\\'+target],shell=False)
    elif kind=='known_exe':
        if Path(target).name.lower() not in STANDARD_APPS: raise ValueError('Unapproved executable')
        subprocess.Popen([target],cwd=str(Path(target).parent),shell=False)
    else: raise ValueError('Unknown app route')

def launch_app(query, apps=None, verify=True):
    if blocked(query): return 'blocked',query,[]
    apps=installed_apps() if apps is None else apps
    routes=launch_routes(query,apps)
    direct=standard_app(query)
    # A known registered browser/office executable is more reliable than
    # forwarding its name through Explorer.
    if direct: routes.insert(0,direct)
    if not routes: return 'missing',query,app_candidates(query,apps)
    for route in routes:
        name,kind,target=route
        try:
            execute_launch_route(route)
        except (OSError,ValueError):
            logging.warning('App launch route failed: %s (%s)',name,kind,exc_info=True)
            continue
        if verify and normalize(query) in KNOWN_EXECUTABLES:
            time.sleep(.6)
            if app_status(query) is True: return 'running',name,[]
        # Never launch another route automatically after a successful
        # dispatch; slow programs may still be starting.
        return 'requested',name,[]
    return 'failed',routes[0][0],[]

def open_app(query):
    status,name,_=launch_app(query)
    return {'blocked':'시스템 관리 도구는 음성으로 실행하지 않습니다.',
            'missing':f'{name} 앱을 찾지 못했습니다. 앱 목록을 확인해 주세요.',
            'failed':f'{name} 실행 요청에 실패했습니다.',
            'running':f'{name} 실행 중인 프로세스를 확인했습니다.',
            'requested':f'{name} 실행을 요청했습니다. 시작 완료 여부는 아직 확인되지 않았습니다.'}[status]

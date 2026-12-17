"""Local app discovery and public weather forecasts. No command shell execution."""
import os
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

BLOCK=('powershell','commandprompt','명령프롬프트','registryeditor','레지스트리','terminal','터미널','uninstall','제거','관리자','administrator','task scheduler','작업스케줄러','제어판','controlpanel','windowssecurity','windows보안','설치','installer','setup','제어','systemconfiguration','시스템구성','서비스','services','컴퓨터관리','computer management','taskmanager','작업관리자','settings','설정','remote desktop','원격데스크톱')

def app_request(text):
    k=normalize(text)
    # Match the action at the end, with polite fillers only next to it.
    m=re.fullmatch(r'(.+?)(?:앱|프로그램)?(?:을|를)?(?:좀|조금|한번)?(?:실행시켜(?:줘|주세요)?|실행해(?:줘|주세요|봐)?|실행|열어(?:줘|주세요|봐|줄래)?|켜(?:줘|주세요|봐|줄래)?|시작해(?:줘|주세요)?|띄워(?:줘|주세요)?|틀어(?:줘|주세요)?|실행해줄래)',k)
    if m: return m[1]
    m=re.fullmatch(r'(?:앱|프로그램)(.+?)(?:실행|열기|켜기)',k)
    return m[1] if m else None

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
    if len(names)>1: return None
    return good[0]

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
            if path.suffix.lower() not in ('.lnk','.url') or normalize(path.stem) not in GAME_ALIASES or not path.is_file():
                continue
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

def open_app(query):
    if blocked(query): return '시스템 관리 도구는 음성으로 실행하지 않습니다.'
    a=match_app(query,installed_apps())
    if a is None:
        if normalize(query) in GAME_ALIASES:
            return '설치된 게임 바로가기를 찾지 못했습니다. 게임의 바탕화면 또는 시작 메뉴 바로가기를 확인해 주세요.'
        return f'{query} 앱을 확실히 찾지 못했습니다. 시작 메뉴에 표시된 정확한 앱 이름으로 다시 말해 주세요.'
    name,kind,target=a
    if kind=='app':
        import subprocess
        exe=Path(os.environ.get('SystemRoot',r'C:\Windows'))/'explorer.exe'
        subprocess.Popen([str(exe),'shell:AppsFolder\\'+target],shell=False)
    else: os.startfile(target)
    return f'{name} 실행을 요청했습니다.'

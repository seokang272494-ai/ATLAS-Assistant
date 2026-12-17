"""Opt-in, approval-based updates from one user-selected public GitHub repository."""
import hashlib
import io
import json
import re
import urllib.request
import urllib.parse
import zipfile
from jarvis_version import VERSION

FILES = ('jarvis.py','jarvis_core.py','jarvis_features.py','setup_model.py','jarvis_version.py','jarvis_updater.py','jarvis_apply.py')
ASSET = 'JARVIS_release.zip'
LIMIT = 8 * 1024 * 1024
REPO = re.compile(r'[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}\Z')


def valid_repo(repo):
    return bool(REPO.fullmatch(repo)) and repo.split('/')[1] not in ('.','..')


def version(value):
    if not isinstance(value,str) or not re.fullmatch(r'v?\d{1,5}\.\d{1,5}\.\d{1,5}',value):
        raise ValueError('Invalid version')
    return tuple(map(int,value.lstrip('v').split('.')))


class GithubRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        p=urllib.parse.urlsplit(newurl)
        if p.scheme!='https' or p.hostname not in ('github.com','api.github.com','release-assets.githubusercontent.com','objects.githubusercontent.com') or p.username or p.password or p.port not in (None,443):
            raise ValueError('Unexpected download destination')
        return super().redirect_request(req,fp,code,msg,headers,newurl)


def fetch(url,limit):
    req=urllib.request.Request(url,headers={'User-Agent':'JARVIS-Updater/0.3','Accept':'application/vnd.github+json' if 'api.github.com' in url else 'application/octet-stream'})
    with urllib.request.build_opener(GithubRedirect()).open(req,timeout=15) as res:
        data=res.read(limit+1)
    if len(data)>limit: raise ValueError('Download too large')
    return data


def check(repo):
    if not valid_repo(repo): raise ValueError('Invalid repository')
    info=json.loads(fetch(f'https://api.github.com/repos/{repo}/releases/latest',1024*1024))
    tag=info['tag_name']
    if info.get('draft') or info.get('prerelease') or version(tag)<=version(VERSION): return None
    assets=[a for a in info['assets'] if a['name']==ASSET]
    if len(assets)!=1: raise ValueError('Release archive missing')
    a=assets[0]; digest=a.get('digest') or ''
    if not re.fullmatch(r'sha256:[0-9a-fA-F]{64}',digest): raise ValueError('Release has no SHA-256 digest')
    expected=f'https://github.com/{repo}/releases/download/{tag}/{ASSET}'
    if a['browser_download_url'].lower()!=expected.lower(): raise ValueError('Unexpected release URL')
    if not 0<a['size']<=LIMIT: raise ValueError('Invalid release size')
    return {'tag':tag,'url':a['browser_download_url'],'digest':digest[7:].lower(),'size':a['size'],'repo':repo}


def unpack(data,tag):
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        infos=z.infolist()
        if len(infos)!=len(FILES) or set(i.filename for i in infos)!=set(FILES): raise ValueError('Unexpected archive contents')
        if any(i.file_size>1024*1024 or i.is_dir() or (i.external_attr>>16)&0o170000==0o120000 for i in infos): raise ValueError('Invalid archive member')
        result={name:z.read(name) for name in FILES}
    expected=re.fullmatch(rb"VERSION\s*=\s*['\"]([0-9.]+)['\"]\s*",result['jarvis_version.py'])
    if not expected or version(expected.group(1).decode())!=version(tag): raise ValueError('Archive version mismatch')
    for name,body in result.items(): compile(body,name,'exec')
    return result


def download(release):
    data=fetch(release['url'],LIMIT)
    if len(data)!=release['size'] or hashlib.sha256(data).hexdigest()!=release['digest']: raise ValueError('Integrity check failed')
    unpack(data,release['tag'])
    return data

"""Per-user Telegram credentials backed by DPAPI or Linux Secret Service."""
import ctypes,json,os,re,secrets,subprocess,sys
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from threading import RLock
from ctypes import wintypes


class VaultError(Exception):pass


class WindowsProtector:
    class Blob(ctypes.Structure):
        _fields_=[('size',wintypes.DWORD),('data',ctypes.POINTER(ctypes.c_ubyte))]
    def _convert(self,value,encrypt):
        if os.name!='nt':raise VaultError('telegram_secure_storage_unavailable')
        if not isinstance(value,bytes) or len(value)>200000:raise VaultError('telegram_vault_invalid')
        source=ctypes.create_string_buffer(value);entropy=ctypes.create_string_buffer(b'SNIPER/telegram-vault/v1/current-user')
        src=self.Blob(len(value),ctypes.cast(source,ctypes.POINTER(ctypes.c_ubyte)));ent=self.Blob(len(entropy.raw)-1,ctypes.cast(entropy,ctypes.POINTER(ctypes.c_ubyte)));out=self.Blob()
        crypt=ctypes.WinDLL('crypt32',use_last_error=True);kernel=ctypes.WinDLL('kernel32',use_last_error=True)
        fn=crypt.CryptProtectData if encrypt else crypt.CryptUnprotectData
        fn.argtypes=[ctypes.POINTER(self.Blob),ctypes.c_wchar_p if encrypt else ctypes.c_void_p,ctypes.POINTER(self.Blob),ctypes.c_void_p,ctypes.c_void_p,wintypes.DWORD,ctypes.POINTER(self.Blob)];fn.restype=wintypes.BOOL
        kernel.LocalFree.argtypes=[ctypes.c_void_p];kernel.LocalFree.restype=ctypes.c_void_p
        if not fn(ctypes.byref(src),'SNIPER Telegram' if encrypt else None,ctypes.byref(ent),None,None,1,ctypes.byref(out)):raise VaultError('telegram_vault_unavailable')
        try:return ctypes.string_at(out.data,out.size)
        finally:kernel.LocalFree(out.data)
    def seal(self,value):return self._convert(value,True)
    def open(self,value):return self._convert(value,False)


class SecretServiceStore:
    """Ubuntu's system keyring owns the credential record and its encryption."""

    def __init__(self,root):
        self.scope=sha256(str(Path(root).resolve()).encode('utf-8')).hexdigest()

    def _run(self,operation,value=None):
        args=['/usr/bin/secret-tool',operation]
        if operation=='store':
            args+=['--label','SNIPER PRO Telegram profiles']
        args+=['application','sniper-pro','profile-store',self.scope]
        try:
            return subprocess.run(args,input=value if value is not None else b'',
                                  stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                                  timeout=10,check=False)
        except (OSError,subprocess.TimeoutExpired):
            raise VaultError('telegram_vault_unavailable') from None

    def read(self):
        result=self._run('lookup')
        if result.returncode==1 and not result.stdout and not result.stderr:
            return None
        if result.returncode or not result.stdout or len(result.stdout)>200001:
            raise VaultError('telegram_vault_unavailable')
        return result.stdout

    def write(self,value):
        if len(value)>200000:
            raise VaultError('telegram_vault_invalid')
        if self._run('store',value).returncode:
            raise VaultError('telegram_vault_unavailable')


class TelegramVault:
    def __init__(self,root,protector=None):
        self.root=Path(root);self.path=self.root/'profiles.dpapi';self.lock=RLock();self.error=None
        self.secret_service=SecretServiceStore(self.root) if protector is None and sys.platform.startswith('linux') else None
        self.protector=protector or (None if self.secret_service else WindowsProtector())
        self.storage='linux_secret_service' if self.secret_service else 'windows_dpapi_current_user'
        self.value={'version':1,'selected':None,'profiles':[]}
        try:
            raw=None
            if self.secret_service:
                raw=self.secret_service.read()
            elif self.path.exists():
                if self.path.stat().st_size>200000:raise VaultError('telegram_vault_invalid')
                raw=self.protector.open(self.path.read_bytes())
            if raw is not None:
                value=json.loads(raw.decode('utf-8'));self._validate(value);self.value=value
        except (VaultError,OSError,UnicodeError,ValueError,TypeError):self.error='telegram_vault_unavailable'
    @staticmethod
    def _validate(value):
        if not isinstance(value,dict) or set(value)!={'version','selected','profiles'} or value['version']!=1 or not isinstance(value['profiles'],list) or len(value['profiles'])>20:raise VaultError('telegram_vault_invalid')
        ids=set()
        for p in value['profiles']:
            if not isinstance(p,dict) or set(p)!={'id','label','token','username','bot_id','chat_id'}:raise VaultError('telegram_vault_invalid')
            if not isinstance(p['id'],str) or not re.fullmatch('[a-f0-9]{32}',p['id']) or p['id'] in ids:raise VaultError('telegram_vault_invalid')
            ids.add(p['id'])
            if not isinstance(p['label'],str) or not 1<=len(p['label'])<=50 or ':' in p['label'] or any(ord(c)<32 for c in p['label']):raise VaultError('telegram_profile_label_invalid')
            if not isinstance(p['token'],str) or not re.fullmatch(r'[0-9]{5,20}:[A-Za-z0-9_-]{30,100}',p['token']):raise VaultError('telegram_vault_invalid')
            if not isinstance(p['username'],str) or not re.fullmatch('[A-Za-z0-9_]{5,32}',p['username']) or type(p['bot_id']) is not int or p['bot_id']<=0:raise VaultError('telegram_vault_invalid')
            if p['chat_id'] is not None and (type(p['chat_id']) is not int or p['chat_id']<=0):raise VaultError('telegram_vault_invalid')
        if value['selected'] is not None and value['selected'] not in ids:raise VaultError('telegram_vault_invalid')
    def _commit(self,value):
        if self.error:raise VaultError(self.error)
        self._validate(value)
        encoded=json.dumps(value,ensure_ascii=False).encode('utf-8')
        if self.secret_service:
            self.secret_service.write(encoded)
            self.value=value
            return
        sealed=self.protector.seal(encoded);self.root.mkdir(parents=True,exist_ok=True);temp=self.path.with_suffix('.tmp')
        try:
            with temp.open('wb') as f:f.write(sealed);f.flush();os.fsync(f.fileno())
            temp.replace(self.path)
        except OSError:raise VaultError('telegram_vault_unavailable') from None
        self.value=value
    def public(self):
        with self.lock:return {'storage':self.storage,'error':self.error,'selected':self.value['selected'],'profiles':[{k:p[k] for k in ('id','label','username')}|{'paired':p['chat_id'] is not None} for p in self.value['profiles']]}
    def bot_ids(self):
        with self.lock:
            return {profile['bot_id'] for profile in self.value['profiles']}
    def get(self,profile_id=None):
        with self.lock:
            if self.error:raise VaultError(self.error)
            target=profile_id if profile_id is not None else self.value['selected']
            return deepcopy(next((p for p in self.value['profiles'] if p['id']==target),None))
    def save(self,token,username,bot_id,label=None):
        with self.lock:
            if label is not None and not isinstance(label,str):raise VaultError('telegram_profile_label_invalid')
            value=deepcopy(self.value);profile=next((p for p in value['profiles'] if p['token']==token),None)
            if profile is None:
                if len(value['profiles'])>=20:raise VaultError('telegram_profile_limit')
                profile={'id':secrets.token_hex(16),'label':label or '@'+username,'token':token,'username':username,'bot_id':bot_id,'chat_id':None};value['profiles'].append(profile)
            else:
                if profile['bot_id']!=bot_id:raise VaultError('telegram_profile_identity_mismatch')
                profile['username']=username
                if label:profile['label']=label
            value['selected']=profile['id'];self._commit(value);return deepcopy(profile)
    def pair(self,profile_id,chat_id):
        with self.lock:
            value=deepcopy(self.value);profile=next((p for p in value['profiles'] if p['id']==profile_id),None)
            if not profile:raise VaultError('telegram_profile_not_found')
            profile['chat_id']=chat_id;self._commit(value)
    def delete(self,profile_id):
        with self.lock:
            if not self.get(profile_id):raise VaultError('telegram_profile_not_found')
            value=deepcopy(self.value);value['profiles']=[p for p in value['profiles'] if p['id']!=profile_id]
            if value['selected']==profile_id:value['selected']=None
            self._commit(value)

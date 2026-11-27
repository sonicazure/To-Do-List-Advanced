"""Provider settings shared by the Qt frontend and detached worker, without SDK imports.

Task records contain only public profiles. Credentials are bound to provider AND
endpoint, so changing a provider cannot send its key to another service.
"""
import hashlib
import json
import os
from pathlib import Path
import tempfile
from urllib.parse import urlsplit

APP_DIR = Path(__file__).resolve().parent
from product_paths import DATA_ROOT,CONFIG_ROOT
SETTINGS_FILE = DATA_ROOT/'settings/models.json'
CATALOG_FILE = CONFIG_ROOT/'providers.json'


def catalog():
    return json.loads(CATALOG_FILE.read_text(encoding='utf-8'))['providers']


def read_settings():
    try:
        data = json.loads(SETTINGS_FILE.read_text(encoding='utf-8'))
        if not isinstance(data, dict) or not isinstance(data.get('profiles', {}), dict) or not isinstance(data.get('credentials', {}), dict):
            raise ValueError()
        if data.get('selected','deepseek') not in {item['id'] for item in catalog()}:
            raise ValueError()
        if any(not isinstance(value,str) for value in data.get('credentials',{}).values()):
            raise ValueError()
        return data
    except FileNotFoundError:
        return {'selected': 'deepseek', 'profiles': {}, 'credentials': {}}
    except (ValueError, TypeError):
        raise ValueError('模型设置文件无法读取，请检查data/settings/models.json。') from None


def validate_profile(profile):
    provider = profile.get('provider')
    if provider not in {item['id'] for item in catalog()}:
        raise ValueError('请选择模型厂商。')
    model = str(profile.get('model', '')).strip()
    endpoint = str(profile.get('base_url', '')).strip().rstrip('/')
    try:parsed = urlsplit(endpoint)
    except ValueError:raise ValueError('请输入有效的接口地址。') from None
    if not model or any(c.isspace() for c in model) or '{' in model:
        raise ValueError('请输入有效的模型名称。')
    if (not parsed.hostname or '{' in endpoint or any(c.isspace() for c in endpoint) or parsed.username or parsed.password or parsed.query or parsed.fragment or
            (parsed.scheme != 'https' and not (parsed.scheme == 'http' and parsed.hostname in ('localhost', '127.0.0.1', '::1')))):
        raise ValueError('请填写完整的 HTTPS 接口地址；本机服务可使用 HTTP。')
    return {'provider': provider, 'model': model, 'base_url': endpoint}


def default_profile(provider='deepseek'):
    item = next(item for item in catalog() if item['id'] == provider)
    return {'provider': provider, 'model': item['model'], 'base_url': item['base_url'].rstrip('/')}


def active_profile():
    data = read_settings()
    selected = data.get('selected', 'deepseek')
    return validate_profile(profile_for(selected, data))


def profile_for(provider, data=None):
    """Upgrade known former presets at the official endpoint; keep custom profiles."""
    data = read_settings() if data is None else data
    preset = next(item for item in catalog() if item['id'] == provider)
    profile = dict(data.get('profiles', {}).get(provider, default_profile(provider)))
    if (profile.get('base_url', '').rstrip('/') == preset['base_url'].rstrip('/')
            and profile.get('model') in preset.get('previous_models', ())):
        profile['model'] = preset['model']
    return profile


def credential_id(profile):
    return hashlib.sha256((profile['provider']+'\n'+profile['base_url'].rstrip('/')).encode()).hexdigest()


def resolve_key(profile):
    profile = validate_profile(profile)
    data = read_settings()
    saved = data.get('credentials', {}).get(credential_id(profile), '')
    if saved:
        return saved
    preset = next(item for item in catalog() if item['id'] == profile['provider'])
    # Environment and legacy keys are valid only for their preset endpoint.
    if profile['base_url'] == preset['base_url'].rstrip('/'):
        value = os.environ.get(preset.get('env', ''), '')
        if value:
            return value
        if profile['provider'] == 'deepseek':
            try:
                for line in (DATA_ROOT/'settings/api_key.txt').read_text(encoding='utf-8').splitlines():
                    name, sep, value = line.partition('=')
                    if sep and name.strip() == 'DEEPSEEK_API_KEY' and value.strip():
                        return value.strip()
            except FileNotFoundError:
                pass
    raise ValueError('所选厂商尚未设置 API Key，请在“密钥”中填写后继续。')


def save_profile(profile, key):
    profile = validate_profile(profile)
    key = key.strip()
    if key and any(c.isspace() for c in key):
        raise ValueError('请输入有效的单行 API Key。')
    if not key:
        resolve_key(profile)  # Empty input keeps only this endpoint's saved key.
    data = read_settings()
    data.setdefault('profiles', {})[profile['provider']] = profile
    data['selected'] = profile['provider']
    if key:
        data.setdefault('credentials', {})[credential_id(profile)] = key
    SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix='.model-settings-', suffix='.tmp', dir=SETTINGS_FILE.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.flush();os.fsync(stream.fileno())
        os.replace(temporary, SETTINGS_FILE)
    finally:
        Path(temporary).unlink(missing_ok=True)
    return profile

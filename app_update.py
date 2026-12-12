"""Source-only GitHub updates. This file also runs as an independent recovery helper.

Never extract an archive over the installation: only validated source paths are
copied. UserData, runtimes, models, recordings and Git metadata are not managed.
"""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
import zipfile

REPOSITORY = 'waterfield2024/mojiokosi'
# Old installations only understand flat files on main. That branch stays
# available as their one-time upgrade. Packaged releases are on stable.
BRANCH = 'stable'
API = f'https://api.github.com/repos/{REPOSITORY}'
MAX_FILE = 16 * 1024 * 1024
MAX_TOTAL = 80 * 1024 * 1024
NO_WINDOW = 0x08000000 if os.name == 'nt' else 0
SOURCE_DIRS = {'docs', 'licenses', 'tests', 'reuse_model', '.github'}
ROOT_FILES = {'.gitignore', '.gitattributes', 'LICENSE', 'README.md',
              'THIRD_PARTY_NOTICES.md', 'requirements.txt', 'requirements-lock.txt', 'requirements-macos.txt', 'whisper.ico'}
RESOURCES = {'resources/whisper.ico', 'resources/whisper_hf_manifest.json',
             'resources/granite_model_manifest.json', 'resources/haas_model_manifest.json'}
REQUIREMENTS = {'requirements/requirements.txt', 'requirements/requirements-lock.txt',
                'requirements/requirements-macos.txt'}
REQUIRED = RESOURCES | REQUIREMENTS | {
    'app.py', 'app_update.py', 'run.py', 'bootstrap.cmd', 'start.cmd', 'setup.cmd',
    'start.command', 'setup.command', 'whisper_local/__init__.py', 'whisper_local/paths.py',
    'whisper_local/ui/main_window.py', 'whisper_local/ui/update_ui.py',
    'whisper_local/core/engine.py', 'whisper_local/setup/setup_local.py',
    'whisper_local/setup/setup_mac.py', 'whisper_local/setup/portable_runtime.py'}

# Exact flat sources shipped in this bridge. ZIP/clone installs have no previous receipt.
BRIDGE_FILES = {
    'app_jobs.py': 'a7a2d21b319e262dae63a67718aff81029faf1f4',
    'asr.py': 'ea10e8f6ad18282e01048445a746807d8f1b555b',
    'audio_video.py': '50a1bfc892fd81097f502c270240939464e5e13f',
    'caption_timeline.py': '2ea7d355f5e23f3384edadd1a9dbd01cc7292776',
    'caption_timeline_ui.py': 'e00b47c2a4d941a7f8e871b5e970118660b12ef3',
    'caption_timing.py': 'c1ff948c1bf58fe09ed8cc3ee8c38ba34892b33f',
    'caption_timing_ui.py': 'b1954b35269d9a6eb5058ba512b8a540acb04d12',
    'comparison.py': '667216e2aa6c0411a3e9d460c155910c5ab793c6',
    'comparison_audio.py': '39e2740862d2acc1a8dfb23c81b5f7b0bb209903',
    'comparison_audio_range.py': '47243b4c437c818bae95d7914091edbba266f7dd',
    'comparison_audio_ui.py': '0fc466f9ea75b361358cfb7fbbba900167a20dcf',
    'comparison_diff.py': 'c06f510a13e715768a16ee6c1c0d8d387f3e4411',
    'comparison_merge.py': '92329e9cad9d6697f2c3a4cf2ef3229b4e8b4d39',
    'comparison_merge_ui.py': 'e24ca34d46b95442341dd401ac82ef38c6515df6',
    'comparison_ui.py': '053089a40d0511dfbe7f2666a816e9aa45316246',
    'comparison_waveform.py': '88b0e76502d8b6761d7f91e7a27548814cee49f3',
    'comparison_waveform_ui.py': '5ba558d4bebf638951da0486aae549d3d44d7513',
    'context_ai.py': '22c5ebb2f105db10b8fa6fae3cdc515e824be04e',
    'context_ui.py': '0f24de075b9dab2287d3f9c67ecfef38370ffa7c',
    'correction_memory.py': '38b932bda2f29e294508fe6e12a9475c75f56642',
    'correction_ui.py': '8698857757d5793877842ca8d63c5f8d25ac24a3',
    'corrections.py': '80b57bc62560e197915b088789787bf4fd57e899',
    'data_backup.py': '372664203ed6c41df0f9d6d58d04f5e0e6417aef',
    'data_backup_ui.py': '7f14316276e29339dffc911cdb8c515d4cd4bc7b',
    'data_storage.py': '726d636a7151ec6f93da8e9f2f8a86bc9c294576',
    'engine.py': '92f385242588363a1bde4f9759f7ce08f127f535',
    'file_segmentation.py': 'ac154a8bb7d8e29caf9812ae819c81ff8a2977db',
    'file_segmentation_ui.py': '9254839163910c330b28e90849c901c2740bd3af',
    'file_transcription.py': 'b2dc6882cb20ec33803d488ae5718c0055775f04',
    'global_hotkey.py': 'dee42461a692bcfc2c2e5f7b4873bfc4348bc3e1',
    'granite_asr.py': '4b8e2e8c12de9bd8cdbe1ea777bb136c9c44b5f4',
    'granite_decode.py': '48e269dff8fd198d5437c981a97394363fb3f42c',
    'granite_model.py': '46c1881d97a902491880eae0cbd4057498a5bbe3',
    'granite_model_manifest.json': 'f0a600a5a69d4b3b42d770dc7daf72da142c46db',
    'granite_worker.py': '2b1fc199cc4aac6e34576d1b183ea16d144a51d1',
    'haas_asr.py': 'a71455c58760888f680af040d39df619d6b2232c',
    'haas_decode.py': 'aeb0992e5a8cb30f7c0953c67043185797553290',
    'haas_model.py': 'f3004c00b5f6ab823dfc0f189b1877f401cc4f40',
    'haas_model_manifest.json': '8928c4f9f2649776da992c98b003ac2810ce77c8',
    'haas_worker.py': '2801147fe7f90b4fb8ddfe6b3f93204a56d4c492',
    'history_audio.py': '2d6fe1c2d35f1ef902116a45bb315b61e0a53fd7',
    'history_ui.py': '52fc0bcde2aa20ee367ee38515a8689b9f13ed41',
    'layout_upgrade.py': '6fdacb7e5de9359d726ad7f4e5eb0d5d7383e190',
    'live_context.py': 'b36472b6fa1209643cc0e097f577dc6a23d8bbc6',
    'live_models.py': '90247f2b0620de142f1fc3789f12238b2560c70b',
    'live_noise.py': '0a97d8b99d99da20840fdb2b744a420cbd56db76',
    'live_organization.py': 'f3e7db4069c7a02fe2439ad202caa1d27a834e33',
    'live_process.py': 'ba6ac897bc8d4b748eed81bec375fe4ea8dff472',
    'live_prompt.py': '2d9e8ce04481b94e5497cc63398dc455714a33f6',
    'live_shortcut.py': 'd23002fb83d33839c1ab739d19cb9c939b6c590d',
    'live_speakers.py': 'd99e49303d2a8f4675285c258b9ae5014c265876',
    'local_ai_runtime.py': '73568856c12a9cd20627cfb626af0d599d602f0a',
    'mac_audio.py': 'c2d8974cc241f53bf6a4b5d1d94e75d393d33286',
    'mac_native.py': '2f7706082a8619b3a3f919668234a981639759c5',
    'manual_corrections.py': 'dee30fa9e162a2890cf2bcc0566a5ba85a9fe655',
    'native_errors.py': 'ba9b9af32a445be2e82a83b84bf4665c2a53902b',
    'noun_search.py': '981c8acdefc143e156d40a03066855aeac278bfe',
    'overlap.py': 'ee8bff078034eb595070859131c34ab66119ea68',
    'overlap_captions.py': '8f7f3ed4aa3bbdd4b7d644f3790e01567f7b723a',
    'overlap_model.py': '1b770c8be8347480ced22fcfd67e78bcd2c2e8a6',
    'overlap_service.py': 'b9ef6da69a923ddeff268f04ac52b8605130a0fd',
    'overlap_ui.py': 'e22eee7eaecfa5f4ab7b822d907d01c659e82376',
    'overlap_worker.py': '43587ccf7cbfb901020ce02d04ef627a8005aa5e',
    'overlay_preferences.py': '47282a050f19a3c2736a48808b5b3d91c64a5acd',
    'platform_support.py': '3c454dac2bef38f3c8b8b02911fe2f10d147c39c',
    'portable_runtime.py': '11dd50619efd9caf63502c8c0b2b1d8c952de84e',
    'preview_audio.py': 'b0a3b8668b30602970e2710194f003f2f442770b',
    'preview_edits.py': '0b02177d64112d1b51a8ea5aeb6bb08fda30d54b',
    'preview_playback.py': 'd754c402be794d3a257bf6065d9ba8d628757a35',
    'preview_speakers.py': '94efe6a5d68d2f779450b24fc3ccdc85a1b68c92',
    'realtime.py': '8566db6f85e9bb17a226b4967ddfe262fb68ad6b',
    'realtime_asr.py': '7a5cf30670c1fac848dd031765763084a9fc9e92',
    'realtime_audio.py': '401e5496e978a62d8b6f5620171465515fce6f9f',
    'realtime_events.py': 'b42f4d22ab6c80db01fe280d7bb1daf6cac047e0',
    'realtime_settings_ui.py': '6eac22736d0c11e49ccb65ea366ccc846e445fa8',
    'realtime_ui.py': 'b468e7279771edb08bca5222ec1e1e949bc4c551',
    'recognition_models.py': '74b6b5a9d9e0035663f8fcc6959be823f38d9fe9',
    'recognizer_process.py': 'f224b0e8d2d7a8fdb048b5a413b7023e42110ce6',
    'recording_settings.py': '701ca597aca84b88f6cc7be5d7bdf264c2cd9f27',
    'recording_speakers.py': 'b6970f85f8a02e8692542dfbaf244afcd5eb4e3c',
    'requirements-lock.txt': '232b0bc0c6857681abce80556f088f3286f5bb63',
    'requirements-macos.txt': 'd6c4368d807f1540883a00c45c14a6e60c024148',
    'requirements.txt': 'cef192199f3a1e71f923eda706f96a4ada1a65cf',
    'research_library.py': 'a9123256540cdc0de86a5f26c5b65454c376f802',
    'research_ui.py': 'b297ec2934cbcc9ca5c94870a5a9c8ad8cc48e56',
    'research_vectors.py': 'dad903067df13b095d9863b91dbd41df20c9e520',
    'restore_undo.py': 'aaf2fe092b29661c85677add0de82a5bd670ef41',
    'result_media.py': '161792bd1b76cd52d2ab6c53c7f8e2e32e1cdab2',
    'reuse_assets.py': '54422d450368fa30b55c4486761b8a556e82d41f',
    'reuse_process.py': 'd7a615c74df4c7946cffc3ef3e9edb7c6c324caa',
    'reuse_runtime.py': 'a8f0918bbfb279e99fbd70744f5d490efddfba90',
    'reuse_worker.py': '91aa361c54bad04951b490ee4ab23ecdd8ddc403',
    'screen_capture.py': '374b6614bc8e6c9fcfaceb9f3210184c87df1098',
    'screen_capture_worker.py': '685f3fb7fa79a03fdebea3eeaad917874373fbe1',
    'setup_local.py': 'd7f47171fd250bf2971299c70e6eaa7e2c0603a9',
    'setup_mac.py': '0fb588bcb3c14b3c5581cca3a6eae1f183d674aa',
    'speaker_history.py': '0479a4bc8c368a03aec6460c75600785033c3941',
    'speaker_memory.py': '5ba8f5de7c7329cb296f0e12d69b68de797cbb34',
    'speaker_memory_ui.py': 'faf6076b17141b46ae41799d13d423311c4ca07d',
    'speaker_model.py': '9aab03cc1d6c46e960f92995324a10d98ce524a7',
    'speaker_pool.py': 'f2cad8fe46130433fb4faf9af9743c5143606cbd',
    'speaker_relearning.py': 'caac570e7d7bba855eb84bb2483ae1c30a291cf3',
    'speaker_review.py': 'b173ef9baa3e0ec0efd9905e44ad6ee36ce20ff1',
    'speaker_review_ui.py': '8595dee82afe0e4e869160bf3ac3b540b490fe11',
    'speaker_ui.py': '548982d1784ef7cef098b0db884da2b6575544fa',
    'speakers.py': '0e3e0d57a0a5623b8700efd21a82856390257b59',
    'speech_gate.py': 'af4da9d9446e830d4b8d91046f469b4b49edc321',
    'speech_preferences.py': '999a36fd97eef128fdbe4dd5e2fc19c9f71dafe0',
    'subtitle_overlay.py': '914cc73e7bd8003bd203d9009a6d2f4ea337cab7',
    'tests/test_layout_upgrade.py': '744449ab4e337b2a49fe401cf26506780bd835f2',
    'transcript_history.py': '2487a8775e4ccbdfa1d0817fd7840a5a5b408d14',
    'transcript_library.py': 'd8dd4c0731b91b44992f87b389186dd904a92aa2',
    'transcript_library_ui.py': '03604ce25e8a74294d06a043e4eb5230440e623e',
    'ui_theme.py': '30d2d9a0bea6c55ee917269592bb844edda1477d',
    'update_ui.py': '0f9082f90c68775e15d51bdc382b36a78b66a85b',
    'user_data.py': 'd1ac9ae7ec02c13423ffd1961bd3764efe9e5a97',
    'utterance_audio.py': '3cb245258a1f142999f933949e5b6a53dcfd3d7b',
    'vertical_subtitles.py': '0a20860dae4523722d171856131cda3f4e938def',
    'video.py': 'fbcf310bb731f2afe4dd8642686d93aefb0b159f',
    'video_layout.py': '5c12f6df96df3f9159f996a8e436986d092c9af8',
    'video_preview_ui.py': '4c4eda8b042bf88d0494897e4a674d92eb5b421d',
    'video_preview_worker.py': 'eead844a8850a0fcf61ac8d5048fd0f1daa14823',
    'video_source_ui.py': 'aebf0a56d63ee985c66f58b6416ee035a4e7ec9d',
    'whisper.ico': 'fdd3363af2ea134296e821327bc6578a33d5bd79',
    'whisper_hf_asr.py': 'c9b675f4440fd7d65e184ac3bc0566a42c490d4b',
    'whisper_hf_file.py': '0bb8ff9496d901d7db991758c8b3237da39265c2',
    'whisper_hf_manifest.json': 'ef553e9f6fae1c980596e40661aee2bb12637d97',
    'whisper_hf_model.py': 'bde88d4d400e0968b6b7b6ca409f97057dbd3a04',
    'whisper_hf_worker.py': '838bbb381b774e0985bcdcbb9eb60c14db77a00a',
    'window_capture.py': '3d23122cce9073af98083394c4e6db2cf1966715',
    'window_settings.py': 'f6510e3d8c9cbed305e6bb6d9d8caeec1378ad6b',
}


def source_path(name):
    """A positive allowlist, independent of GitHub's contents and .gitignore."""
    if not isinstance(name, str) or not name or '\\' in name or ':' in name:
        raise ValueError('更新ファイルのパスが不正です。')
    parts = name.split('/')
    if any(p in ('', '.', '..') or p.endswith((' ', '.')) for p in parts):
        raise ValueError(f'更新ファイルのパスが不正です：{name}')
    for part in parts:
        if (re.search(r'[\x00-\x1f<>"|?*]', part)
                or re.fullmatch(r'(?i)(con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?', part)):
            raise ValueError(f'Windowsで使えない更新ファイル名です：{name}')
    path = PurePosixPath(name)
    if len(parts) == 1:
        allowed = (name in ROOT_FILES or path.suffix in ('.py', '.cmd', '.command')
                   or name.endswith('_manifest.json'))
    elif parts[0] == 'whisper_local':
        # Source packages only. Never include arbitrary data or __pycache__.
        allowed = (path.suffix == '.py' and '__pycache__' not in parts
                   and all(re.fullmatch('[a-z_][a-z0-9_]*', p) for p in (*parts[1:-1], path.stem)))
    elif parts[0] in ('resources', 'requirements'):
        allowed = name in RESOURCES or name in REQUIREMENTS
    else:
        allowed = (parts[0] in SOURCE_DIRS and all(not p.startswith('.') for p in parts[1:])
                   and (path.suffix in ('.py', '.md', '.txt', '.yml', '.yaml')
                        or path.name.endswith(('LICENSE', 'NOTICE'))
                        or name == 'reuse_model/config.json'))
    if not allowed:
        raise ValueError(f'アプリ以外のファイルが更新に含まれています：{name}')
    return name


def inside(base, name):
    """Reject links/junctions as well as lexical traversal before any mutation."""
    base = Path(base).resolve()
    parts = PurePosixPath(name).parts
    if not parts or any(p in ('', '.', '..') for p in parts) or PurePosixPath(name).is_absolute():
        raise ValueError('保存先がアプリのフォルダー外です。')
    current = base
    for part in parts:
        current = current / part
        if current.is_symlink() or (hasattr(current, 'is_junction') and current.is_junction()):
            raise ValueError(f'リンク先には更新できません：{current}')
    if not current.resolve().is_relative_to(base):
        raise ValueError('保存先がアプリのフォルダー外です。')
    return current


def updates_dir(root):
    return inside(root, '.cache/app-updates')


def blob_hash(data):
    return hashlib.sha1(b'blob ' + str(len(data)).encode('ascii') + b'\0' + data).hexdigest()


def file_hash(path):
    if not path.exists():
        return None
    if not path.is_file() or path.stat().st_size > MAX_FILE:
        raise ValueError(f'更新対象を通常のソースファイルとして読めません：{path}')
    return blob_hash(path.read_bytes())


def source_matches(path, digest):
    actual = file_hash(path)
    if actual == digest:
        return True
    # Git may check text out as CRLF; .cmd and the icon retain their exact bytes.
    return bool(actual and path.suffix not in ('.cmd', '.ico')
                and blob_hash(path.read_bytes().replace(b'\r\n', b'\n')) == digest)


def atomic_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        with temp.open('w', encoding='utf-8', newline='\n') as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def atomic_copy(source, target):
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(target.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        with source.open('rb') as src, temp.open('wb') as dst:
            shutil.copyfileobj(src, dst)
            dst.flush()
            os.fsync(dst.fileno())
        if os.name != 'nt' and target.suffix == '.command':
            temp.chmod(0o755)
        os.replace(temp, target)
    finally:
        temp.unlink(missing_ok=True)


def get_url(url, limit):
    request = urllib.request.Request(url, headers={
        'User-Agent': 'Whisper-Local-Updater', 'Accept': 'application/vnd.github+json'})
    try:
        with urllib.request.urlopen(request, timeout=45) as response:
            data = response.read(limit + 1)
        if len(data) > limit:
            raise ValueError('更新データがサイズの上限を超えています。')
        return data
    except urllib.error.HTTPError as exc:
        if exc.code in (403, 429):
            raise OSError('GitHubのアクセス制限です。しばらくしてから「再確認」を押してください。') from exc
        raise OSError(f'GitHubから更新を取得できません（HTTP {exc.code}）。') from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise OSError('GitHubに接続できません。インターネット接続を確認して再試行してください。') from exc


def valid_sha(value):
    return isinstance(value, str) and re.fullmatch('[0-9a-f]{40}', value) is not None


def validate_files(files):
    if not isinstance(files, dict) or not 1 <= len(files) <= 5000:
        raise ValueError('更新ファイルの一覧が不正です。')
    seen = set()
    for name, digest in files.items():
        source_path(name)
        if name.casefold() in seen or not valid_sha(digest):
            raise ValueError('重複したファイル名、または不正なハッシュがあります。')
        seen.add(name.casefold())
    for name in seen:
        if any(str(parent) in seen for parent in PurePosixPath(name).parents if str(parent) != '.'):
            raise ValueError('ファイルとフォルダーの名前が衝突しています。')


def check_latest(root):
    commit = json.loads(get_url(f'{API}/commits/{BRANCH}', 2 * 1024 * 1024))
    sha = commit['sha']
    if not valid_sha(sha):
        raise ValueError('GitHubの更新番号を確認できません。')
    tree = json.loads(get_url(f'{API}/git/trees/{sha}?recursive=1', 4 * 1024 * 1024))
    if tree.get('truncated'):
        raise ValueError('更新ファイルの一覧をすべて取得できませんでした。')
    files, total = {}, 0
    for entry in tree['tree']:
        if entry['type'] == 'tree':
            continue
        if entry['type'] != 'blob' or entry.get('mode') not in ('100644', '100755'):
            raise ValueError('通常のファイル以外が更新に含まれています。')
        size = entry.get('size', 0)
        if not 0 <= size <= MAX_FILE:
            raise ValueError('更新ファイルが大きすぎます。')
        total += size
        if entry['path'] in files:
            raise ValueError('更新ファイルが重複しています。')
        files[entry['path']] = entry['sha']
    if total > MAX_TOTAL:
        raise ValueError('更新全体のサイズが大きすぎます。')
    validate_files(files)
    if not REQUIRED.issubset(files):
        raise ValueError('この更新方式に必要なファイルがGitHubに揃っていません。後で再確認してください。')
    changes = sum(not source_matches(inside(root, name), digest) for name, digest in files.items())
    state = updates_dir(root) / 'installed.json'
    if state.is_file():
        previous = json.loads(state.read_text('utf-8'))
        validate_files(previous['files'])
        changes += sum(name not in files and inside(root, name).exists() for name in previous['files'])
    return {'sha': sha, 'message': commit['commit']['message'].splitlines()[0],
            'date': commit['commit']['committer']['date'], 'files': files, 'changes': changes}


def current_version(root):
    state = updates_dir(root) / 'installed.json'
    if state.is_file():
        try:
            sha = json.loads(state.read_text('utf-8'))['sha']
            if valid_sha(sha):
                return sha[:8]
        except (OSError, ValueError, KeyError):
            pass
    if (Path(root) / '.git').exists():
        try:
            result = subprocess.run(['git', '-C', str(root), 'rev-parse', 'HEAD'],
                                    capture_output=True, text=True, timeout=5, creationflags=NO_WINDOW)
            if result.returncode == 0 and valid_sha(result.stdout.strip()):
                return result.stdout.strip()[:8]
        except (OSError, subprocess.TimeoutExpired):
            pass
    return '初回確認（ファイルの内容で比較します）'


def extract_verified(archive, destination, files):
    validate_files(files)
    seen, prefixes, total = set(), set(), 0
    with zipfile.ZipFile(archive) as bundle:
        if len(bundle.infolist()) > 10000:
            raise ValueError('更新ZIPの項目数が多すぎます。')
        for info in bundle.infolist():
            name = info.filename
            parts = name.rstrip('/').split('/')
            if ('\\' in name or any(p in ('', '.', '..') or ':' in p for p in parts)
                    or (info.external_attr >> 16) & 0o170000 == 0o120000):
                raise ValueError('更新ZIPに不正なパスまたはリンクがあります。')
            prefixes.add(parts[0])
            if info.is_dir():
                continue
            relative = '/'.join(parts[1:])
            source_path(relative)
            if relative not in files or relative.casefold() in seen:
                raise ValueError('更新ZIPとGitHubのファイル一覧が一致しません。')
            total += info.file_size
            if info.file_size > MAX_FILE or total > MAX_TOTAL:
                raise ValueError('更新ZIPの展開サイズが大きすぎます。')
            data = bundle.read(info)
            if blob_hash(data) != files[relative]:
                raise ValueError(f'更新ファイルの検証に失敗しました：{relative}')
            target = inside(destination, relative)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            seen.add(relative.casefold())
    if len(prefixes) != 1 or seen != {name.casefold() for name in files}:
        raise ValueError('更新ZIPのファイルが不足しています。')


def prepare_update(root, release, progress=lambda message: None):
    root = Path(root).resolve()
    if not valid_sha(release['sha']):
        raise ValueError('更新番号が不正です。')
    validate_files(release['files'])
    if not REQUIRED.issubset(release['files']):
        raise ValueError('更新に必要なファイルが不足しています。')
    job = updates_dir(root) / uuid.uuid4().hex
    job.mkdir(parents=True)
    progress('最新版のプログラムをダウンロードしています…')
    archive = job / 'source.zip'
    archive.write_bytes(get_url(f'https://codeload.github.com/{REPOSITORY}/zip/{release["sha"]}', MAX_TOTAL))
    progress('ファイルの内容を検証しています…')
    extract_verified(archive, job / 'payload', release['files'])
    previous_path = updates_dir(root) / 'installed.json'
    previous = json.loads(previous_path.read_text('utf-8')) if previous_path.is_file() else None
    obsolete = {}
    if previous:
        validate_files(previous['files'])
        for name, digest in previous['files'].items():
            if name not in release['files']:
                target = inside(root, name)
                actual = file_hash(target)
                if actual is not None and not source_matches(target, digest):
                    raise ValueError(f'以前のソースが手動で変更されています。先に退避してください：{name}')
                obsolete[name] = actual
    # A direct download of main can upgrade too. Never remove an unknown file.
    for name, digest in BRIDGE_FILES.items():
        if name not in release['files'] and name not in obsolete:
            target = inside(root, name)
            if source_matches(target, digest):
                obsolete[name] = file_hash(target)
    before = {name: file_hash(inside(root, name)) for name in release['files']}
    before.update(obsolete)
    plan = {'version': 1, 'id': job.name, 'sha': release['sha'], 'files': release['files'],
            'before': before, 'previous': previous}
    atomic_json(job / 'plan.json', plan)
    # Run this already-trusted helper, not the downloaded code, during replacement.
    shutil.copyfile(__file__, job / 'helper.py')
    return job


def read_plan(root, job):
    job = Path(job).resolve()
    if job.parent != updates_dir(root).resolve() or not re.fullmatch('[0-9a-f]{32}', job.name):
        raise ValueError('更新用の作業フォルダーが一致しません。')
    inside(updates_dir(root), job.name)
    plan = json.loads((job / 'plan.json').read_text('utf-8'))
    if plan.get('version') != 1 or plan.get('id') != job.name or not valid_sha(plan.get('sha')):
        raise ValueError('更新の記録が不正です。')
    validate_files(plan['files'])
    validate_files({name: digest or '0' * 40 for name, digest in plan['before'].items()})
    if not set(plan['files']).issubset(plan['before']):
        raise ValueError('更新前のファイル一覧が不足しています。')
    inside(job, 'payload')
    inside(job, 'before')
    return plan


def recover_pending(root):
    """Called under installation_lock, including before importing the app at startup."""
    folder = updates_dir(root)
    journal = folder / 'pending.json'
    if not journal.is_file():
        return False
    record = json.loads(journal.read_text('utf-8'))
    token = record.get('id', '')
    if not re.fullmatch('[0-9a-f]{32}', token):
        raise ValueError('未完了の更新記録を確認できません。')
    job = folder / token
    plan = read_plan(root, job)
    # Verify every backup before changing even one installed file.
    for name, digest in plan['before'].items():
        if digest is not None and file_hash(inside(job / 'before', name)) != digest:
            raise ValueError(f'更新前のプログラムを確認できません：{name}')
        inside(root, name)
    for name, digest in plan['before'].items():
        target = inside(root, name)
        if file_hash(target) == digest:
            continue
        if digest is None:
            target.unlink(missing_ok=True)
        else:
            atomic_copy(inside(job / 'before', name), target)
    if plan['previous'] is None:
        (folder / 'installed.json').unlink(missing_ok=True)
    else:
        atomic_json(folder / 'installed.json', plan['previous'])
    journal.unlink()
    return True


def apply_update(root, job, validate=lambda: None, progress=lambda message: None):
    """Caller owns installation_lock. Recoverable if killed at any replacement step."""
    root, job = Path(root).resolve(), Path(job).resolve()
    folder = updates_dir(root)
    if (folder / 'pending.json').exists():
        raise ValueError('前の更新が未完了です。Whisperを一度起動し直してください。')
    plan = read_plan(root, job)
    for name, digest in plan['files'].items():
        if file_hash(inside(job / 'payload', name)) != digest:
            raise ValueError(f'準備した更新ファイルが変わっています：{name}')
    for name, digest in plan['before'].items():
        if file_hash(inside(root, name)) != digest:
            raise ValueError(f'更新準備後にファイルが変更されました。再確認してください：{name}')
    progress('変更前のプログラムを保管しています…')
    for name, digest in plan['before'].items():
        if digest is not None:
            atomic_copy(inside(root, name), inside(job / 'before', name))
    atomic_json(folder / 'pending.json', {'id': job.name})
    try:
        progress('プログラムを更新しています。設定・学習データはそのまま残ります。')
        for name in plan['before']:
            if name in plan['files']:
                atomic_copy(inside(job / 'payload', name), inside(root, name))
            else:
                inside(root, name).unlink(missing_ok=True)
        validate()
        atomic_json(folder / 'installed.json', {'sha': plan['sha'], 'files': plan['files']})
        (folder / 'pending.json').unlink()
    except Exception as exc:
        progress('更新前のプログラムに戻しています…')
        try:
            recover_pending(root)
        except Exception as rollback_error:
            raise OSError(f'更新を中断しました。元のプログラムは {job / "before"} に残しています。\n'
                          f'復旧できなかった理由：{rollback_error}') from exc
        raise OSError(f'更新できなかったため、プログラムを更新前に戻しました。\n{exc}') from exc


@contextmanager
def installation_lock(root, timeout=0):
    folder = updates_dir(root)
    folder.mkdir(parents=True, exist_ok=True)
    stream = (folder / 'application.lock').open('a+b')
    if stream.seek(0, 2) == 0:
        stream.write(b'0'); stream.flush()
    deadline = time.monotonic() + timeout
    try:
        while True:
            try:
                stream.seek(0)
                if os.name == 'nt':
                    import msvcrt
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as exc:
                if time.monotonic() >= deadline:
                    raise OSError('このフォルダーのWhisper、または更新処理が既に起動しています。終了してから再試行してください。') from exc
                time.sleep(0.2)
        yield
    finally:
        stream.close()


def launch_helper(root, job):
    read_plan(root, job)
    python = Path(sys.executable).with_name('pythonw.exe')
    if not python.is_file():
        python = Path(sys.executable)
    return subprocess.Popen([str(python), '-X', 'utf8', str(Path(job) / 'helper.py'),
                             '--apply', str(Path(root).resolve()), str(Path(job).resolve())],
                            cwd=root, creationflags=NO_WINDOW)


def verify_installation(root, job, progress):
    python = Path(root) / ('.venv-macos/bin/python' if sys.platform == 'darwin' else '.venv/Scripts/python.exe')
    progress('必要なライブラリを確認しています。追加の準備には数分かかる場合があります…')
    with (job / 'setup.log').open('w', encoding='utf-8') as log:
        env = dict(os.environ, PYTHONUTF8='1', PYTHONIOENCODING='utf-8')
        for args in (['-m', 'whisper_local.setup.setup_local', '--ensure'], ['-c', 'from app import App']):
            result = subprocess.run([str(python), '-X', 'utf8', *args], cwd=root, env=env,
                                    stdout=log, stderr=subprocess.STDOUT, timeout=3600, creationflags=NO_WINDOW)
            if result.returncode:
                raise OSError(f'起動に必要な準備に失敗しました。詳細：{job / "setup.log"}')


def helper_main(root, job):
    """Visible Tk progress with hidden subprocess consoles; survives app termination."""
    import queue
    import threading
    import tkinter as tk
    from tkinter import ttk
    root, job = Path(root).resolve(), Path(job).resolve()
    window = tk.Tk()
    window.title('Whisperを更新')
    frame = ttk.Frame(window, padding=24)
    frame.pack(fill='both', expand=True)
    ttk.Label(frame, text='Whisperを更新しています', font=('Yu Gothic UI', 15, 'bold')).pack(anchor='w')
    status = tk.StringVar(value='Whisperの終了を待っています…')
    ttk.Label(frame, textvariable=status, wraplength=520).pack(fill='x', pady=16)
    bar = ttk.Progressbar(frame, mode='indeterminate', length=520)
    bar.pack(fill='x'); bar.start(15)
    ttk.Label(frame, text='設定・話者・学習音声・辞書・録音は保存したまま引き継ぎます。').pack(anchor='w', pady=12)
    window.protocol('WM_DELETE_WINDOW', lambda: None)
    events = queue.Queue()

    def work():
        try:
            with installation_lock(root, timeout=30):
                apply_update(root, job, validate=lambda: verify_installation(root, job, lambda text: events.put(('progress', text))),
                             progress=lambda text: events.put(('progress', text)))
            events.put(('done', None))
        except Exception as exc:
            events.put(('error', str(exc)))

    def restart():
        try:
            python = root / ('.venv-macos/bin/python' if sys.platform == 'darwin' else '.venv/Scripts/pythonw.exe')
            subprocess.Popen([str(python), '-X', 'utf8', str(root / 'app.py')], cwd=root, creationflags=NO_WINDOW)
            window.destroy()
        except OSError as exc:
            status.set(f'自動で起動できませんでした。start.cmdから起動してください。\n{exc}')
            window.protocol('WM_DELETE_WINDOW', window.destroy)

    def poll():
        try:
            while True:
                kind, message = events.get_nowait()
                if kind == 'progress':
                    status.set(message)
                elif kind == 'done':
                    bar.stop(); restart(); return
                elif kind == 'error':
                    bar.stop()
                    status.set(message)
                    window.protocol('WM_DELETE_WINDOW', window.destroy)
                    if not (updates_dir(root) / 'pending.json').exists():
                        ttk.Button(frame, text='Whisperを起動', command=restart).pack(side='left')
                    ttk.Button(frame, text='閉じる', command=window.destroy).pack(side='right')
                    return
        except queue.Empty:
            pass
        window.after(100, poll)

    threading.Thread(target=work, daemon=True).start()
    window.after(100, poll)
    window.mainloop()


if __name__ == '__main__':
    if len(sys.argv) == 4 and sys.argv[1] == '--apply':
        helper_main(sys.argv[2], sys.argv[3])
    elif len(sys.argv) == 3 and sys.argv[1] == '--recover':
        try:
            with installation_lock(sys.argv[2]):
                if recover_pending(sys.argv[2]):
                    print('中断した更新を取り消し、更新前のプログラムに戻しました。')
        except (OSError, ValueError) as exc:
            print(str(exc), file=sys.stderr)
            raise SystemExit(1)

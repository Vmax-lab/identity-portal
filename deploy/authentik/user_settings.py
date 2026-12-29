from pathlib import Path

from django.conf.global_settings import PASSWORD_HASHERS as DEFAULT_HASHERS

PASSWORD_HASHERS = [*DEFAULT_HASHERS, "data.legacy_hashers.TeamPBKDF2Hasher"]

# authentik 2026.8 ships its Chinese texts in locale/zh-Hans, but Django looks for zh_Hans, so buttons and errors stay English.
_chinese = Path("/tmp/j4rv1s-locale/zh_Hans")
_chinese.parent.mkdir(exist_ok=True)
if not _chinese.is_symlink():
    try:
        _chinese.symlink_to("/locale/zh-Hans")
    except FileExistsError:  # another worker process got there first
        pass
LOCALE_PATHS = ["./locale", str(_chinese.parent)]

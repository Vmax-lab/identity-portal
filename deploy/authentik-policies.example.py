"""Generic Authentik expressions for example deployments."""

ENROLLMENT_POLICY = '''
import hashlib
import hmac
import uuid
from authentik.core.models import Group
data = request.context.get("prompt_data", {})
catalog = Group.objects.get(name="example-invitations").attributes
invite = catalog.get("invitation", {})
given = str(data.get("invite", "")).strip()
if not invite.get("enabled") or not hmac.compare_digest(hashlib.sha256(given.encode()).hexdigest(), invite.get("digest", "")):
    ak_message("邀请码无效或已停用，请联系团队所有者。")
    return False
username = str(data.get("username", "")).strip()
cohort = str(data.get("cohort", "")).strip()
cohort = cohort[2:] if len(cohort) == 4 and cohort.startswith("20") else cohort
advisor = str(data.get("advisor", "")).strip()
real = str(data.get("real_name", "")).strip()
password = data.get("password", "")
if not 2 <= len(username) <= 24 or not all(c.isalnum() or c in "_-" for c in username):
    ak_message("用户名需为 2–24 个汉字、字母、数字、下划线或短横线。")
    return False
if not (len(cohort) == 2 and cohort.isascii() and cohort.isdigit()):
    ak_message("届请填入学年份后两位，例如 23。")
    return False
if not (1 <= len(advisor) <= 16 and 1 <= len(real) <= 16) or "-" in advisor + real or any(c.isspace() for c in advisor + real):
    ak_message("导师和姓名各 1–16 个字，不含空格和短横线。")
    return False
if not 8 <= len(password) <= 128:
    ak_message("密码需为 8–128 字符。")
    return False
if password != data.get("password_repeat"):
    ak_message("两次输入的密码不一致。")
    return False
# Only these server-built values reach UserWriteStage. In particular, discard
# submitted groups, account type, is_active, role and arbitrary attributes.
data.clear()
data.update({"username": username, "name": real, "password": password,
             "attributes": {"portal": {"id": str(uuid.uuid4()), "owner": False,
                "amax_role": "member", "manages": [], "grants": {}, "session_version": 0,
                "realname": {"cohort": cohort, "advisor": advisor, "name": real}}}})
return True
'''

RECOVERY_PASSWORD_POLICY = '''data = request.context.get("prompt_data", {})
password = data.get("password", "")
if not 8 <= len(password) <= 128 or password != data.get("password_repeat"):
    ak_message("请输入 8–128 字符的新密码，两次输入需一致。")
    return False
data.clear()
data["password"] = password
return True'''

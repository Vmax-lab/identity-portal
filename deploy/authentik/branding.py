"""J4RV1S 身份服务样式：登录、注册、改密码页和主站「同一个清晨」是一套；页脚放「回主站」；顺带补齐退出后的回跳地址。可重复执行。

docker cp deploy/authentik/brand.css <authentik-server>:/tmp/brand.css
docker cp deploy/authentik/brand <authentik-server>:/tmp/brand
docker exec -i <authentik-server> ak shell < deploy/authentik/branding.py
"""
from pathlib import Path

from authentik.admin.files.manager import get_file_manager
from authentik.admin.files.usage import FileUsage
from authentik.brands.models import Brand
from authentik.core.models import Application
from authentik.flows.models import Flow
from authentik.providers.oauth2.models import OAuth2Provider
from authentik.tenants.models import Tenant


css = Path('/tmp/brand.css').read_text()
# Logo 和背景存进身份服务自己的文件目录。系统是深色还是浅色都用同一套。
files = get_file_manager(FileUsage.MEDIA)
for name in ('dawn-logo.svg', 'dawn-bg.webp'):
    files.save_file('j4rv1s/' + name, Path('/tmp/brand', name).read_bytes())
for brand in Brand.objects.filter(default=True):
    brand.branding_custom_css = css
    brand.branding_title = 'J4RV1S 统一登录'
    brand.branding_logo = 'j4rv1s/dawn-logo.svg'
    brand.branding_default_flow_background = 'j4rv1s/dawn-bg.webp'
    brand.branding_favicon = 'https://www.j4rv1s.xyz/favicon.svg'
    brand.attributes.setdefault('settings', {})['locale'] = 'zh-Hans'
    brand.save()
Flow.objects.filter(slug='portal-enrollment').update(title='注册账号')
Flow.objects.filter(slug='default-authentication-flow').update(title='登录')
# 登录系统自带的英文标题换成中文；%(app)s 由它自己换成平台名。
Flow.objects.filter(slug='default-provider-invalidation-flow').update(title='已退出 %(app)s')
Flow.objects.filter(slug='default-invalidation-flow').update(title='退出登录')
Flow.objects.filter(slug='default-password-change').update(title='修改密码')
Flow.objects.filter(slug__startswith='default-provider-authorization-').update(title='正在进入 %(app)s')
# 每个登录、注册、找回密码页的页脚放「回主站」。地址取主站应用登记的启动地址，不写死；旧名字「返回入口」一并换掉。
# 管理员另外配的页脚链接保留在后面。
portal = Application.objects.filter(slug='portal').values_list('meta_launch_url', flat=True).first()
for tenant in Tenant.objects.all():
    links = [link for link in tenant.footer_links or [] if link.get('name') not in ('返回入口', '回主站')]
    if portal:
        links.insert(0, {'name': '回主站', 'href': portal.rstrip('/') + '/'})
    tenant.footer_links = links
    tenant.save()
# 早期安装的 provider 只登记了登录回调；没有 logout 类型的地址时，带 post_logout_redirect_uri 的退出会被拒（400）。
for provider in OAuth2Provider.objects.filter(name__startswith='portal-'):
    uris = list(provider._redirect_uris)
    for uri in list(uris):
        if uri.get('redirect_uri_type', 'authorization') == 'authorization' and uri['url'].endswith('/auth/callback'):
            logout = {'matching_mode': 'strict', 'url': uri['url'][:-len('auth/callback')], 'redirect_uri_type': 'logout'}
            if logout not in uris:
                uris.append(logout)
    provider._redirect_uris = uris
    provider.save()
print('J4RV1S branding applied.')

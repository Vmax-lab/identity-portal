"""Small server-side adapter for authentik's documented REST API.

The API credential never reaches browsers. Individual grant decisions are read
from authentik, not maintained as another effective permission database here.
"""
from copy import deepcopy
import json
from threading import RLock
from urllib.parse import urljoin, urlparse
import requests


class DirectoryError(RuntimeError):
    def __init__(self, message, status_code=None):
        super().__init__(message)
        self.status_code = status_code


class Directory:
    def __init__(self, base_url, token):
        self.base = base_url.rstrip("/") + "/api/v3/"
        self.token = token
        self.lock = RLock()

    def call(self, method, path, *, data=None, params=None):
        url = urljoin(self.base, path)
        if not url.startswith(self.base):
            raise DirectoryError("身份服务地址配置不正确。")
        with requests.Session() as client:
            client.trust_env = False
            try:
                response = client.request(method, url, json=data, params=params,
                                          headers={"Authorization": "Bearer " + self.token},
                                          timeout=(3, 12), allow_redirects=False)
            except requests.RequestException as error:
                raise DirectoryError("账号服务暂时无法连接，请稍后重试。") from error
        if response.status_code not in (200, 201, 204):
            # Upstream responses may echo user data. Keep them out of public errors.
            raise DirectoryError(f"账号服务未完成操作（{response.status_code}）。", response.status_code)
        return response.json() if response.content else None

    def pages(self, path, **params):
        result, page = [], 1
        while True:
            data = self.call("GET", path, params={**params, "page": page, "page_size": 100})
            result.extend(data["results"])
            if not data["pagination"].get("next"):
                return result
            page += 1
            if page > 1000:
                raise DirectoryError("账号列表过大，请联系管理员。")

    def users(self):
        return [user for user in self.pages("core/users/")
                if user.get("attributes", {}).get("portal", {}).get("id")]

    def user(self, pk):
        return self.call("GET", f"core/users/{int(pk)}/")

    def by_id(self, identity_id):
        return next((u for u in self.users() if u["attributes"]["portal"]["id"] == identity_id), None)

    def catalog(self):
        groups = self.pages("core/groups/", name="portal-catalog")
        exact = [g for g in groups if g["name"] == "portal-catalog"]
        if len(exact) != 1:
            raise DirectoryError("平台目录尚未配置完成。")
        return exact[0]

    def applications(self):
        return self.catalog()["attributes"]["applications"]

    def update_portal(self, pk, change, *, sync_display_name=False):
        """Merge with the latest attributes and send a single directory update."""
        with self.lock:
            user = self.user(pk)
            attributes = deepcopy(user.get("attributes", {}))
            portal = attributes.setdefault("portal", {})
            change(portal)
            # Compare serialized types too. True and 1 are distinct role values.
            if (not sync_display_name or user.get("name") == portal["realname"]["name"]) and (
                json.dumps(attributes, sort_keys=True) == json.dumps(user.get("attributes", {}), sort_keys=True)
            ):
                return user
            data = {"attributes": attributes}
            if sync_display_name:
                data["name"] = portal["realname"]["name"]
            return self.call("PATCH", f"core/users/{int(pk)}/", data=data)

    def update_application(self, app_id, change):
        with self.lock:
            group = self.catalog()
            attributes = deepcopy(group["attributes"])
            app = next((a for a in attributes["applications"] if a["id"] == app_id), None)
            if app is None:
                raise ValueError("未找到这个平台。")
            change(app)
            self.call("PATCH", f"core/groups/{group['pk']}/", data={"attributes": attributes})
            return app

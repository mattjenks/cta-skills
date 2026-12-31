"""A fake Google People API and token endpoint, used in place of the adapter's `send`."""

from __future__ import annotations

import copy
import json
from urllib.parse import parse_qs, urlsplit


class FakeGoogle:
    def __init__(self):
        self.contacts: dict[str, dict] = {}
        self.groups: dict[str, str] = {}  # group ID -> name, user groups only
        self.requests: list[tuple[str, str]] = []
        self.headers: list[dict[str, str]] = []
        self.bodies: list[bytes | None] = []
        self.fail: dict[str, int | Exception] = {}  # URL part -> answer, every time
        self.fail_once: dict[str, int | Exception] = {}  # the same, used up by one request
        self.lose_reply: set[str] = set()  # does the work, then the reply is lost
        self._issued = 0
        self._token = ""
        self._created = 0

    def add(self, contact_id, name, numbers=(), phone="", email="", address="", company=""):
        source_id = contact_id.split("/")[-1]
        meta = {"source": {"type": "CONTACT", "id": source_id}}
        person = {
            "resourceName": contact_id,
            "metadata": {"sources": [{"type": "CONTACT", "id": source_id, "etag": "etag-1"}]},
            "names": [{"displayName": name, "metadata": meta}],
        }
        if phone:
            person["phoneNumbers"] = [{"value": phone, "type": "mobile", "metadata": meta}]
        if email:
            person["emailAddresses"] = [{"value": email, "type": "home", "metadata": meta}]
        if address:
            person["addresses"] = [{"formattedValue": address, "type": "home", "metadata": meta}]
        if company:
            person["organizations"] = [{"name": company, "metadata": meta}]
        if numbers:
            person["userDefined"] = [{"key": "Customer number", "value": n, "metadata": meta} for n in numbers]
        self.contacts[contact_id] = person

    def expire(self):
        """The current access token stops working."""
        self._token = ""

    def send(self, method, url, headers, body, seconds):
        self.requests.append((method, url))
        self.headers.append(dict(headers))
        self.bodies.append(body)
        for part in list(self.fail_once):
            if part in url:
                return self._scripted(self.fail_once.pop(part))
        for part, answer in self.fail.items():
            if part in url:
                return self._scripted(answer)
        status, reply = self._answer(method, url, headers, body)
        if any(part in url for part in self.lose_reply):
            raise TimeoutError("the reply was lost")
        return status, json.dumps(reply).encode()

    def _scripted(self, answer):
        if isinstance(answer, Exception):
            raise answer
        # A scripted 400 stands for a refused version tag.
        error = {"code": answer, "status": "FAILED_PRECONDITION" if answer == 400 else "SCRIPTED"}
        return answer, json.dumps({"error": error}).encode()

    def _answer(self, method, url, headers, body):
        parts = urlsplit(url)
        query = {k: v[0] for k, v in parse_qs(parts.query, keep_blank_values=True).items()}
        if parts.netloc == "oauth2.googleapis.com":
            self._issued += 1
            self._token = f"access-{self._issued}"
            return 200, {"access_token": self._token, "expires_in": 3599, "token_type": "Bearer"}
        if not self._token or headers.get("Authorization") != f"Bearer {self._token}":
            return 401, {"error": {"code": 401, "status": "UNAUTHENTICATED"}}
        path = parts.path.removeprefix("/v1/")
        sent = json.loads(body) if body else {}
        if path == "people:searchContacts":
            return self._search(query["query"], int(query.get("pageSize", 10)))
        if path == "people/me/connections":
            page, token = self._page(list(self.contacts.values()), query)
            return 200, {"connections": copy.deepcopy(page), **token}
        if path == "people:createContact":
            return self._create(sent)
        if path == "contactGroups" and method == "GET":
            groups = [{"resourceName": "contactGroups/myContacts", "name": "myContacts",
                       "groupType": "SYSTEM_CONTACT_GROUP"}]
            groups += [{"resourceName": g, "name": n, "groupType": "USER_CONTACT_GROUP"}
                       for g, n in self.groups.items()]
            page, token = self._page(groups, query)
            return 200, {"contactGroups": page, **token}
        if path == "contactGroups" and method == "POST":
            return self._new_group(sent["contactGroup"]["name"])
        if path.endswith("/members:modify"):
            return self._modify(path.removesuffix("/members:modify"), sent["resourceNamesToAdd"])
        if path.endswith(":updateContact"):
            return self._update(path.removesuffix(":updateContact"), query["updatePersonFields"], sent)
        if method == "GET" and path in self.contacts:
            return 200, copy.deepcopy(self.contacts[path])
        return 404, {"error": {"code": 404, "status": "NOT_FOUND"}}

    def _page(self, items, query):
        start = int(query.get("pageToken") or 0)
        end = start + int(query.get("pageSize", 100))
        return items[start:end], ({"nextPageToken": str(end)} if end < len(items) else {})

    def _search(self, text, size):
        asked = text.casefold().split()
        found = []
        for person in self.contacts.values():
            fields = [v.get("displayName") or v.get("value") or v.get("name") or ""
                      for key in ("names", "nicknames", "organizations", "phoneNumbers", "emailAddresses")
                      for v in person.get(key, [])]
            words = " ".join(fields).casefold().split()
            if asked and all(any(w.startswith(a) for w in words) for a in asked):
                found.append({"person": copy.deepcopy(person)})
        return 200, ({"results": found[:size]} if found else {})

    def _create(self, sent):
        self._created += 1
        source_id = f"new{self._created}"
        contact_id = f"people/{source_id}"
        meta = {"source": {"type": "CONTACT", "id": source_id}}
        person = {"resourceName": contact_id,
                  "metadata": {"sources": [{"type": "CONTACT", "id": source_id, "etag": "etag-1"}]}}
        for key, items in sent.items():
            person[key] = [{**item, "metadata": meta} for item in items]
        for name in person.get("names", []):
            name["displayName"] = name["unstructuredName"]
        self.contacts[contact_id] = person
        return 200, copy.deepcopy(person)

    def _update(self, contact_id, mask, sent):
        person = self.contacts.get(contact_id)
        if person is None:
            return 404, {"error": {"code": 404, "status": "NOT_FOUND"}}
        current = person["metadata"]["sources"][0]
        if sent["metadata"]["sources"][0]["etag"] != current["etag"]:
            return 400, {"error": {"code": 400, "status": "FAILED_PRECONDITION"}}
        for field in mask.split(","):
            person[field] = copy.deepcopy(sent.get(field, []))
        current["etag"] += "x"
        return 200, copy.deepcopy(person)

    def _new_group(self, name):
        if name in self.groups.values():
            return 409, {"error": {"code": 409, "status": "ALREADY_EXISTS"}}
        group_id = f"contactGroups/g{len(self.groups) + 1}"
        self.groups[group_id] = name
        return 200, {"resourceName": group_id, "name": name, "groupType": "USER_CONTACT_GROUP"}

    def _modify(self, group_id, members):
        if group_id not in self.groups:
            return 404, {"error": {"code": 404, "status": "NOT_FOUND"}}
        missing = [m for m in members if m not in self.contacts]
        for contact_id in members:
            if contact_id in self.contacts:
                self.contacts[contact_id].setdefault("memberships", []).append(
                    {"contactGroupMembership": {"contactGroupResourceName": group_id},
                     "metadata": {"source": {"type": "CONTACT"}}})
        return 200, ({"notFoundResourceNames": missing} if missing else {})

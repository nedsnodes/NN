"""Find the accounts, above all the agents', whose edits and words don't count as a person's."""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from nn_gdocs.agent_oauth_tokens import list_accounts

DEFAULT_IGNORE_CONFIG_PATH = Path.home() / ".config" / "nedsnodes" / "human-edits-watch.json"


@dataclass(frozen=True)
class IgnoredAccounts:
    """Case-insensitive set of agent account identifiers to ignore."""

    emails: frozenset[str] = frozenset()
    display_names: frozenset[str] = frozenset()
    user_ids: frozenset[str] = frozenset()
    permission_ids: frozenset[str] = frozenset()
    ignore_self: bool = True

    def matches(self, author: dict[str, Any] | None) -> bool:
        if not isinstance(author, dict) or not author:
            return False
        if self.ignore_self and author.get("me") is True:
            return True
        for key in ("email", "emailAddress"):
            val = author.get(key)
            if isinstance(val, str) and val.strip().lower() in self.emails:
                return True
        for key in ("display_name", "displayName"):
            val = author.get(key)
            if isinstance(val, str) and val.strip().lower() in self.display_names:
                return True
        user_val = author.get("user")
        if isinstance(user_val, str) and user_val.strip().lower() in self.user_ids:
            return True
        for key in ("permission_id", "permissionId"):
            val = author.get(key)
            if isinstance(val, str) and val.strip().lower() in self.permission_ids:
                return True
        return False


def resolve_ignored_accounts(
    raw_specs: list[str] | None = None,
    *,
    config_path: Path | None = None,
    installed_accounts: list[str] | None = None,
    resolve_identity: Callable[[str], dict[str, Any]] | None = None,
    ignore_self: bool = True,
) -> IgnoredAccounts:
    """Resolve ``--ignore-accounts`` specs + optional config into normalized ``IgnoredAccounts``.

    Accepts local ``nn-gdocs`` account names (e.g. ``agy``, ``claude``, ``codex``), email
    addresses, ``users/<id>`` IDs, or explicit ``name:<Display Name>`` specs. Unknown bare
    account names raise ``ValueError`` so typos are never silently treated as display names.
    With no ``raw_specs`` and no config file, defaults to all locally configured ``nn-gdocs``
    accounts; a config file that names no account raises ``ValueError``.
    """
    emails: set[str] = set()
    display_names: set[str] = set()
    user_ids: set[str] = set()
    permission_ids: set[str] = set()

    known_accounts = set(installed_accounts if installed_accounts is not None else list_accounts())
    tokens: list[str] = []

    cfg_file = config_path if config_path is not None else (DEFAULT_IGNORE_CONFIG_PATH if DEFAULT_IGNORE_CONFIG_PATH.exists() else None)
    if cfg_file is not None:
        if not cfg_file.exists():
            raise ValueError(f"Ignore-accounts config file not found: {cfg_file}")
        raw_cfg = json.loads(cfg_file.read_text(encoding="utf-8"))
        if not isinstance(raw_cfg, dict):
            raise ValueError(f"Ignore-accounts config must be a JSON object: {cfg_file}")
        for key in ("ignore_accounts", "ignore_emails", "ignore_display_names", "ignore_user_ids", "ignore_permission_ids"):
            value = raw_cfg.get(key) or []
            if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
                raise ValueError(f"{key} must be a list of strings in the ignore-accounts config: {cfg_file}")
        for item in raw_cfg.get("ignore_accounts") or []:
            if item.strip():
                tokens.append(item.strip())
        for item in raw_cfg.get("ignore_emails") or []:
            if item.strip():
                emails.add(item.strip().lower())
        for item in raw_cfg.get("ignore_display_names") or []:
            if item.strip():
                display_names.add(item.strip().lower())
        for item in raw_cfg.get("ignore_user_ids") or []:
            if item.strip():
                user_ids.add(item.strip().lower())
        for item in raw_cfg.get("ignore_permission_ids") or []:
            if item.strip():
                permission_ids.add(item.strip().lower())

    if raw_specs:
        for spec in raw_specs:
            for part in spec.split(","):
                cleaned = part.strip()
                if cleaned:
                    tokens.append(cleaned)

    if not tokens and not emails and not display_names and not user_ids and not permission_ids:
        if cfg_file is not None:
            raise ValueError(f"Ignore-accounts config names no account: {cfg_file}. Name the agent accounts in it, or delete it to use every local account.")
        tokens.extend(sorted(known_accounts))

    for tok in tokens:
        low = tok.lower()
        if "@" in tok:
            emails.add(low)
        elif low.startswith("users/"):
            user_ids.add(low)
        elif low.startswith("name:"):
            dn_val = tok[5:].strip().lower()
            if not dn_val:
                raise ValueError("Empty display name in --ignore-accounts 'name:' entry.")
            display_names.add(dn_val)
        elif tok in known_accounts:
            if resolve_identity is not None:
                ident = resolve_identity(tok)
                if isinstance(ident, dict):
                    em = ident.get("email") or ident.get("emailAddress")
                    if isinstance(em, str) and em.strip():
                        emails.add(em.strip().lower())
                    dn = ident.get("display_name") or ident.get("displayName")
                    if isinstance(dn, str) and dn.strip():
                        display_names.add(dn.strip().lower())
                    pid = ident.get("permission_id") or ident.get("permissionId")
                    if isinstance(pid, str) and pid.strip():
                        permission_ids.add(pid.strip().lower())
        else:
            known_list = ", ".join(sorted(known_accounts)) or "(none)"
            raise ValueError(
                f"Unknown --ignore-accounts entry {tok!r}: not a configured local account ({known_list}), email, users/<id>, or name:<display name>."
            )

    return IgnoredAccounts(
        emails=frozenset(emails),
        display_names=frozenset(display_names),
        user_ids=frozenset(user_ids),
        permission_ids=frozenset(permission_ids),
        ignore_self=ignore_self,
    )


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs human-edits-watch --help\n")
    sys.exit(2)

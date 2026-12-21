# Account linking: map a SocialUser to a local user account.
#
# The app owns user creation through a ``find_or_create`` callback; this
# module owns the (provider, provider_id) -> user_id link records so a
# returning social login resolves to the same local account even if the
# provider email changes. Persist links in your database in production
# (implement ``AccountLinkStore``); ``InMemoryLinkStore`` is for tests and
# single-process prototypes.
#
# Security note: only auto-link by email inside your find_or_create when
# ``social.email_verified`` is True (or the provider is known to verify
# emails, e.g. GitHub's verified flag). Linking on an unverified email
# lets an attacker who registers that email at a lax provider take over
# the local account.
from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

from spanstack_oauth.core import OAuthError, SocialUser


class AccountLinkConflictError(OAuthError):
    """This social identity is already linked to a different local user."""


@dataclass(frozen=True)
class LinkedAccount:
    provider: str
    provider_id: str
    user_id: Any
    email: str | None = None
    created_at: float = 0.0


@runtime_checkable
class AccountLinkStore(Protocol):
    def get(self, provider: str, provider_id: str) -> LinkedAccount | None: ...

    def link(self, account: LinkedAccount) -> LinkedAccount:
        """Insert a link. Idempotent for the same user; conflict otherwise."""
        ...

    def unlink(self, provider: str, provider_id: str) -> bool: ...

    def for_user(self, user_id: Any) -> list[LinkedAccount]: ...


class InMemoryLinkStore:
    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self.clock = clock
        self._links: dict[tuple[str, str], LinkedAccount] = {}
        self._lock = threading.Lock()

    def get(self, provider: str, provider_id: str) -> LinkedAccount | None:
        with self._lock:
            return self._links.get((provider, str(provider_id)))

    def link(self, account: LinkedAccount) -> LinkedAccount:
        key = (account.provider, str(account.provider_id))
        with self._lock:
            existing = self._links.get(key)
            if existing is not None:
                if existing.user_id != account.user_id:
                    raise AccountLinkConflictError(
                        f"{account.provider} account {account.provider_id} is already "
                        f"linked to a different user"
                    )
                return existing
            stored = LinkedAccount(
                provider=account.provider,
                provider_id=str(account.provider_id),
                user_id=account.user_id,
                email=account.email,
                created_at=account.created_at or self.clock(),
            )
            self._links[key] = stored
            return stored

    def unlink(self, provider: str, provider_id: str) -> bool:
        with self._lock:
            return self._links.pop((provider, str(provider_id)), None) is not None

    def for_user(self, user_id: Any) -> list[LinkedAccount]:
        with self._lock:
            return [link for link in self._links.values() if link.user_id == user_id]


# Callback contract: given a SocialUser, return the local user (an object
# with an ``id`` attribute, or a bare id). It may find by verified email or
# create a fresh account; it is only called when no link exists yet.
FindOrCreate = Callable[[SocialUser], Any]
GetUser = Callable[[Any], Any]


@dataclass(frozen=True)
class LinkResult:
    user: Any
    user_id: Any
    linked_account: LinkedAccount
    created_link: bool  # False when a previous link was reused


def _user_id_of(user: Any) -> Any:
    user_id = getattr(user, "id", None)
    return user if user_id is None else user_id


class AccountLinker:
    """Resolve social logins to local users through a link store.

    >>> linker = AccountLinker(InMemoryLinkStore(), find_or_create=my_callback)
    >>> result = linker.resolve(social_user)   # doctest: +SKIP
    """

    def __init__(
        self,
        store: AccountLinkStore,
        find_or_create: FindOrCreate,
        *,
        get_user: GetUser | None = None,
    ) -> None:
        self.store = store
        self.find_or_create = find_or_create
        self.get_user = get_user

    def resolve(self, social: SocialUser) -> LinkResult:
        existing = self.store.get(social.provider, social.provider_id)
        if existing is not None:
            user = self.get_user(existing.user_id) if self.get_user else existing.user_id
            return LinkResult(
                user=user, user_id=existing.user_id, linked_account=existing, created_link=False
            )
        user = self.find_or_create(social)
        if user is None:
            raise OAuthError("find_or_create callback returned None")
        user_id = _user_id_of(user)
        linked = self.store.link(
            LinkedAccount(
                provider=social.provider,
                provider_id=social.provider_id,
                user_id=user_id,
                email=social.email,
            )
        )
        return LinkResult(user=user, user_id=user_id, linked_account=linked, created_link=True)

    def link_existing(self, social: SocialUser, user: Any) -> LinkedAccount:
        """Attach a social identity to an already-authenticated user."""
        return self.store.link(
            LinkedAccount(
                provider=social.provider,
                provider_id=social.provider_id,
                user_id=_user_id_of(user),
                email=social.email,
            )
        )

    def unlink(self, provider: str, provider_id: str) -> bool:
        return self.store.unlink(provider, provider_id)


def link_or_create_user(
    social: SocialUser,
    *,
    find_or_create: FindOrCreate,
    store: AccountLinkStore,
    get_user: GetUser | None = None,
) -> LinkResult:
    """One-shot convenience wrapper around :class:`AccountLinker`."""
    return AccountLinker(store, find_or_create, get_user=get_user).resolve(social)

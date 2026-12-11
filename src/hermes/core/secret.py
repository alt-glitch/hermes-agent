"""A credential that cannot be printed, logged, formatted or pickled by accident.

`Secret(value)` holds an API key, a token or a password. Every way Python turns an object into
text (`repr`, `str`, an f-string with or without a format spec, `%s`/`%r` in a log call, an
exception's message or arguments) shows `Secret('**********')` or `**********`; pickling,
`copy.deepcopy` into a new object and `json.dumps` refuse or keep the mask. The value comes out
only through `reveal()`, at the moment it goes on the wire or into a file meant for it, so every
place a credential leaves the program is one grep away.

The class has no `__dict__` (`vars()` has nothing to show), no `__len__` and no hash (both
would tell something about the value); equality runs in constant time. It is falsy when empty,
so "is a key configured" stays a plain `if`.
"""

from __future__ import annotations

from typing import Final, NoReturn

MASK: Final = "**********"


class Secret:
    __slots__ = ("_value",)
    _value: str

    def __init__(self, value: str) -> None:
        if not isinstance(value, str):
            raise TypeError(f"Secret holds text, not {type(value).__name__}")
        object.__setattr__(self, "_value", value)

    def reveal(self) -> str:
        """The credential itself. Call it where the value is sent or written, nowhere else."""
        return self._value

    def __setattr__(self, name: str, value: object) -> NoReturn:
        raise AttributeError("Secret is immutable")

    def __delattr__(self, name: str) -> NoReturn:
        raise AttributeError("Secret is immutable")

    def __repr__(self) -> str:
        return f"Secret('{MASK}')"

    def __str__(self) -> str:
        return MASK

    def __format__(self, spec: str) -> str:
        return format(MASK, spec) if spec else MASK

    def __bool__(self) -> bool:
        return bool(self._value)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Secret):
            return NotImplemented
        import hmac  # here: `hmac` pulls in `hashlib` (~1.5 ms), and comparing secrets is rare

        return hmac.compare_digest(self._value.encode(), other._value.encode())

    __hash__ = None  # a hash of the value would be a fingerprint of it

    def __reduce__(self) -> NoReturn:
        raise TypeError("a Secret cannot be pickled; reveal() it where it is meant to go")

    def __copy__(self) -> Secret:
        return self

    def __deepcopy__(self, memo: object) -> Secret:
        return self

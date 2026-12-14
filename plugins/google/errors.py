"""The one error type of the Google sign-in code (main's `hermes_cli.auth_constants.AuthError`, which the plugin
imported from Hermes' core): the words for the person, and what the caller should do about it."""


class AuthError(RuntimeError):
    """A sign-in, refresh or revocation step failed. `code` is the OAuth error or the plugin's own name for it;
    `relogin_required` means only a new sign-in helps; `retryable` that trying again later may."""

    def __init__(self, message: str, *, provider: str = "google", code: str = "", relogin_required: bool = False,
                 retryable: bool | None = None, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.provider = provider
        self.code = code
        self.relogin_required = relogin_required
        self.retryable = retryable
        self.retry_after = retry_after

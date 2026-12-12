"""Typed outcomes of the Model box (docs/BLACK_BOX_ARCHITECTURE.md sections 2.3 and 7). A reply is the Ok outcome;
every other outcome is one of these errors. Messages are fixed text: provider error text can echo the host URL
(OLLAMA_HOST may carry user:pass@), so it is never copied into a message; the cause stays on ``__cause__``."""


class ModelError(Exception):
    code = "MODEL_ERROR"
    retryable = False
    default_message = "model error"

    def __init__(self, message: str | None = None):
        self.message = message or self.default_message
        super().__init__(self.message)


class ModelUnavailable(ModelError):
    """The provider cannot be reached or answered with an HTTP/transport error."""
    code = "MODEL_UNAVAILABLE"
    retryable = True
    default_message = "model provider unavailable"


class ModelTimeout(ModelError):
    """The provider did not answer within the configured timeout."""
    code = "MODEL_TIMEOUT"
    retryable = True
    default_message = "model provider timed out"


class ModelMalformed(ModelError):
    """The provider answered, but the reply could not be read (not JSON, wrong shape, bad tool arguments)."""
    code = "MODEL_MALFORMED"
    default_message = "model reply could not be read"


class ModelRefused(ModelError):
    """Defined for the contract only. Not emitted: no refusal behaviour exists yet (work order step 10)."""
    code = "MODEL_REFUSED"
    default_message = "model refused the request"


class UnknownOption(ModelError):
    """A caller passed a provider option the box does not allow (G-78). The key is not echoed."""
    code = "MODEL_UNKNOWN_OPTION"
    default_message = "model option not allowed"


class UnknownProvider(ModelError):
    """MODEL_PROVIDER names a provider this build does not have (the app must not start with it)."""
    code = "MODEL_UNKNOWN_PROVIDER"
    default_message = "unknown model provider"

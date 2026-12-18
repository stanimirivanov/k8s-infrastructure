"""Forward historical physical admission imports to the selected provider."""

from src.k8s_infrastructure_provider.host_admission import (
    Refusal as Refusal,
)
from src.k8s_infrastructure_provider.host_admission import (
    compat,
)
from src.k8s_infrastructure_provider.host_admission import (
    evaluate as evaluate,
)
from src.k8s_infrastructure_provider.host_admission import (
    validate as validate,
)

CATEGORIES = compat.CATEGORIES
GIB = compat.GIB
MAX_AGE_SECONDS = compat.MAX_AGE_SECONDS
POLICY = compat.POLICY
digest = compat.digest
integer = compat.integer

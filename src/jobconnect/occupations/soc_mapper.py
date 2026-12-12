"""
Map O*NET-SOC codes to validated `.00` codes.

A detailed code such as 15-2051.01 is mapped through the official O*NET-SOC 2019 to
2018 SOC crosswalk (15-2051), and the `.00` code (15-2051.00) is accepted only if it
exists in the loaded O*NET taxonomy. Suffixes are never rewritten blindly.
"""

import re
from typing import Iterable, Optional, Set

from jobconnect.occupations.models import SocMapping
from jobconnect.occupations.onet_loader import OnetCatalog

ONET_CODE_RE = re.compile(r"^\d{2}-\d{4}\.\d{2}$")


def map_to_00(
    code: str,
    catalog: OnetCatalog,
    supported_codes: Optional[Iterable[str]] = None,
) -> SocMapping:
    """
    Map an O*NET-SOC code to its `.00` occupation, validated against the catalog.

    ``supported_codes`` is the list of `.00` codes the job source accepts. When it is
    None (the MDES list is not known yet), ``mdes_supported`` stays None rather than
    assuming support.
    """
    code = (code or "").strip()
    if not ONET_CODE_RE.match(code):
        return SocMapping(
            source_code=code,
            status="invalid_code",
            reason="Not an O*NET-SOC code (expected format NN-NNNN.NN).",
        )

    occupation = catalog.get(code)
    if occupation is None:
        return SocMapping(
            source_code=code,
            status="unmapped",
            reason=f"Code is not in the O*NET {catalog.version} taxonomy.",
        )

    if not occupation.soc_code:
        return SocMapping(
            source_code=code,
            status="unmapped",
            reason="No official SOC crosswalk entry for this code.",
        )

    target_code = f"{occupation.soc_code}.00"
    target = catalog.get(target_code)
    if target is None or target.soc_code != occupation.soc_code:
        return SocMapping(
            source_code=code,
            soc_code=occupation.soc_code,
            status="unmapped",
            reason=f"SOC {occupation.soc_code} has no .00 occupation in the O*NET taxonomy.",
        )

    supported: Optional[Set[str]] = set(supported_codes) if supported_codes is not None else None
    reason = (
        "Code is already the .00 occupation."
        if code == target_code
        else f"Rolled up to {target_code} via the O*NET-SOC to 2018 SOC crosswalk."
    )
    return SocMapping(
        source_code=code,
        soc_code=occupation.soc_code,
        target_code=target_code,
        target_title=target.title,
        status="mapped",
        reason=reason,
        mdes_supported=None if supported is None else target_code in supported,
    )

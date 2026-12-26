"""Source-only measurement extraction and deterministic checks against a proposed observation."""
from __future__ import annotations

import re

from behive.engine.research_intent import build_intent


def normalized(text):
    return re.sub(r"\s+", " ", str(text or "")).strip().casefold()


def contains(text, phrase):
    return bool(phrase and re.search(r"(?<!\w)" + re.escape(normalized(phrase)) +
                                     r"(?!\w)", normalized(text)))


_EXPERIMENT = re.compile(
    r"\b(fig(?:ure)?|table|experiment|panel|trial|cohort)\.?\s*"
    r"(\d+[a-z]?|[a-z](?=\s*[:.)]))\b", re.I)


def labels(text):
    return {("figure" if kind.casefold() == "fig" else kind.casefold(), index.casefold())
            for kind, index in _EXPERIMENT.findall(text or "")}


def source_window(body, quote):
    """Keep contiguous evidence, with no overview cuts or splices between experiments."""
    body = re.sub(r"\s+", " ", body).strip()
    quote = re.sub(r"\s+", " ", quote).strip()
    pos = body.lower().find(quote.lower()) if quote else -1
    if pos < 0:
        return ""
    end = pos + len(quote)
    start = max(0, pos - 1800)
    stop = min(len(body), end + 900)
    # A specific panel/experiment boundary is stronger than a shared paper title.
    preceding = list(_EXPERIMENT.finditer(body, start, pos))
    following = _EXPERIMENT.search(body, end, stop)
    if _EXPERIMENT.match(quote):
        start = pos
    elif preceding:
        start = preceding[-1].start()
    if following:
        stop = following.start()
    return body[start:stop].strip()


def _exposure_terms(question):
    """Only insist on an exposure when the question actually identifies one."""
    question = normalized(question)
    for pattern in (
        r"\b(?:effects?|impact|influence) of (.+?) (?:on|upon)\b",
        r"\b(?:does|do|can|could) (.+?) (?:affect|change|alter|impact|influence)\b",
        r"^(.+?) (?:and )?(?:effects?|impact|influence) on\b",
        r"\blinks? (.+?) (?:exposure )?to\b",
    ):
        match = re.search(pattern, question)
        if match:
            named = re.sub(r"^(?:the |a |an )?(?:(?:administration|use|application) of )?", "", match[1])
            named = re.sub(r"\s+(?:alone|use|exposure|treatment)$", "", named)
            for entity in build_intent(question).primary_entities:
                if any(contains(named, t) for t in entity["aliases"]):
                    return entity["aliases"]
            if named and len(named.split()) <= 4 and named not in {"what", "which", "how"}:
                return [named]
    return []


def _same_span(a, b):
    return contains(a, b) or contains(b, a)


def _systems(text):
    # Preserve named arms, abbreviated species and pooled cultures even when a
    # different arm's result sentence omits their names.
    text = text.replace("*", "")
    names = {f"{a[0].lower()}. {b}" for a, b in
             re.findall(r"\b([A-Z]\.)\s+([a-z]{3,})\b", text)}
    for genus, species in re.findall(
            r"\b([A-Z][a-z]{2,})\s+([a-z]{3,})\b(?=\s*(?:\(|,|;|and\b|or\b|cultures?|species|strains?))", text):
        if genus not in {"The", "For", "When", "After", "Compared", "Both", "All", "Experimental", "Control"}:
            names.add(f"{genus[0].lower()}. {species}")
    if re.search(r"\bco[- ]?cultures?\b", text, re.I):
        names.add("co-culture")
    names.update(normalized(x) for x in re.findall(
        r"\b(?i:group|arm|strain|line|system|model|species|cohort|sample|device|variant)\s+[A-Z0-9]\b", text))
    return names


def _direction(text):
    if re.search(r"\b(no significant|not significant|no association|not associated|no difference|did not|unchanged)\b", text, re.I):
        return "null"
    up = re.search(r"\b(increase[ds]?|higher|elevated|rose)\b", text, re.I)
    down = re.search(r"\b(decrease[ds]?|lower|reduced|fell)\b", text, re.I)
    return "increase" if up and not down else "decrease" if down and not up else None


def reconcile(question, claim, quote, body, fields, blind, numbers):
    """Both reviewers must point to the same comparison, never just the same paper."""
    report = {"method": "blind_source_extraction", "status": "withheld", "fields": {}}

    def withhold(reason):
        return {**report, "reason": reason}

    if blind["status"] != "measured":
        return withhold("No unambiguous source comparison: " + str(blind.get("reason") or "")[:300])
    window = source_window(body, quote)
    evidence = report["fields"]
    for key in ("result", "experiment", "population", "intervention", "comparator",
                "contrast", "measured_outcome", "dose", "duration", "effect_size"):
        value = str(blind.get(key) or "").strip()
        if value and not contains(window, value):
            return withhold(f"Blind {key} is not verbatim in the cited experiment.")
        if value:
            evidence[key] = value
    result = evidence.get("result", "")
    if len(result) < 15 or not _same_span(result, quote):
        return withhold("Blind result is not the cited observation.")
    experiment = evidence.get("experiment", "")
    marker = labels(experiment)
    if len(marker | labels(result) | labels(quote)) > 1 or not labels(claim) <= marker:
        return withhold("Experiment or figure differs from the cited measurement.")
    if labels(window) and not marker:
        return withhold("Cited result lacks a resolved experiment or figure.")
    if marker and len(labels(window)) > 1:
        return withhold("Multiple experiment labels in context; recheck the specific panel.")
    for key in ("population", "intervention", "measured_outcome", "comparator"):
        if key == "comparator" and not fields.get(key):
            continue
        if not evidence.get(key) or not _same_span(fields.get(key), evidence[key]):
            return withhold(f"The two readings disagree on {key.replace('_', ' ')} for this result.")

    exposure = evidence["intervention"]
    comparator = evidence.get("comparator", "")
    contrast = evidence.get("contrast", "")
    terms = _exposure_terms(question)
    comparative = bool(fields.get("comparator") or re.search(
        r"\b(?:increase[ds]?|decrease[ds]?|reduced|versus|differen(?:t|ce)|lower|higher|relative to)\b", claim, re.I))
    if not comparative and not contrast:
        contrast = exposure
    if not contrast or not _same_span(contrast, exposure):
        return withhold("The measured contrast does not isolate the claimed intervention.")
    if terms and not any(contains(contrast, term) for term in terms):
        return withhold("The factor varied between arms is not the exposure in the question.")
    if any(contains(comparator, term) for term in terms) and not re.search(
            r"\b(?:without|no|nonusers?|unexposed|free of)\b", comparator, re.I):
        return withhold("The requested exposure also appears in the comparator; its effect is not isolated.")
    if terms and re.search(r"\s\+\s|\b(?:plus|combined|combination|and)\b", exposure, re.I) and not contains(question, exposure):
        return withhold("A combined arm is not evidence for its individual components.")

    if not (_systems(claim) | _systems(fields["population"])) <= (_systems(evidence["population"] + ",") | _systems(result)):
        return withhold("Claim includes a population or arm not bound to the cited result.")
    for key in ("dose", "duration", "effect_size"):
        if fields.get(key):
            if not contains(window, fields[key]):
                return withhold(f"{key.replace('_', ' ')} falls outside the cited experiment.")
            if evidence.get(key) and numbers(fields[key]) and not numbers(fields[key]) <= numbers(evidence[key]):
                return withhold(f"Two readings disagree on {key.replace('_', ' ')} or its units.")
    if not numbers(claim) <= numbers(" ".join((result, evidence.get("dose", ""), evidence.get("duration", "")))):
        return withhold("Numbers or units do not belong to this result, dose or time point.")
    if _direction(claim) and _direction(result) and _direction(claim) != _direction(result):
        return withhold("Direction or null result does not match the cited comparison.")
    return {**report, "status": "matched",
            "reason": "Separate source reading agrees on the cited comparison; not independent replication."}

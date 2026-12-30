"""Separate the approved eligibility rules from the terms used to find candidates."""
import re

MEETS = "Meets"
EXCLUDED = "Doesn't meet"
UNCLEAR = "Unclear"

UNDER_FIVE = re.compile(r"\b(?:under|below|younger than|less than)\s*[- ]?\s*(?:5s?|fives?)\b", re.I)
AGE_TERMS = ("children under 5", "under five", "preschool", "preschoolers", "toddlers", "infants", "young children")
SCREEN_TERMS = ("screen time", "screen exposure", "digital media", "screen use")
OUTCOMES = {
    "sleep": ("sleep quality", "sleep disturbance", "sleep problems", "sleep duration", "sleep patterns", "sleep"),
    "cognitive": ("cognitive development", "cognitive function", "cognition"),
    "language": ("language development", "language acquisition", "vocabulary"),
    "physical": ("physical development", "motor development", "physical growth"),
    "behavior": ("behavioral outcomes", "behavioural outcomes", "behavior problems"),
}


def suggestions(question):
    """Provide editable defaults for age-restricted screen research."""
    lower = question.casefold()
    if UNDER_FIVE.search(lower) and "screen" in lower:
        outcome = next((terms for key, terms in OUTCOMES.items() if key in lower), ())
        if outcome:
            return ("Children under 5", "Screen time", outcome[0])
    return ()


def terms(requirement):
    # A researcher can supply their own alternatives separated by |.
    choices = tuple(part.strip() for part in requirement.split("|") if part.strip())
    if len(choices) > 1:
        return choices
    if UNDER_FIVE.search(requirement):
        return AGE_TERMS
    if requirement.casefold() == SCREEN_TERMS[0]:
        return SCREEN_TERMS
    return next((group for group in OUTCOMES.values() if requirement.casefold() == group[0]), choices)


def query_for(source, criteria, attempt, wording=""):
    groups = []
    for requirement in criteria:
        alternatives = terms(requirement)
        if not alternatives:
            raise ValueError("Each criterion needs a search term.")
        # Start with specific phrases and expand the same concepts on retry.
        expanded = alternatives[:min(len(alternatives), 2 + 2 * (attempt - 1))]
        if attempt > 1 and len(alternatives) == 1:
            words = re.findall(r"[\w-]+", alternatives[0])
            if len(words) > 1:
                expanded += (" ".join(words[-1 if attempt == 3 else -2:]),)
        if attempt > 1 and wording:
            # Keep the original concept even if the Planner drops it in a rephrase.
            matching = tuple(t for t in alternatives if t.casefold() in wording.casefold())
            expanded += matching
        groups.append(tuple(dict.fromkeys(expanded)))
    if source == "arXiv sample":
        return "Fixed sample"
    if source == "Semantic Scholar":
        return " + ".join("(" + " | ".join(f'"{term}"' for term in group) + ")" for group in groups)
    if source == "arXiv":
        return " AND ".join("(" + " OR ".join(f'all:"{term}"' for term in group) + ")" for group in groups)
    if source == "PubMed":
        query = " AND ".join("(" + " OR ".join(f'"{term}"[Title/Abstract]' for term in group) + ")" for group in groups)
        return query + " AND hasabstract AND free full text[sb]"
    query = " AND ".join("(" + " OR ".join(f'"{term}"' for term in group) + ")" for group in groups)
    if source == "Europe PMC":
        return f"TITLE_ABS:({query}) AND OPEN_ACCESS:Y AND HAS_ABSTRACT:Y"
    if source == "ERIC":
        return query + " AND e_fulltextactual:1"
    if source == "OpenAlex":
        return query
    raise ValueError(f"Unknown search source: {source}")


def check(status, quote="", reason=""):
    return {"status": status, "quote": quote, "reason": reason}


def age_check(abstract):
    """Use explicit ranges as hard limits. Mixed cohorts require separate evidence."""
    adults = re.search(r"\b(?:university students|college students|young adults|adult participants|undergraduate (?:medical )?students)\b", abstract, re.I)
    if adults and not re.search(r"\b(?:children|infants|toddlers|preschoolers)\b", abstract, re.I):
        return check(EXCLUDED, adults.group(), "The participants are adults.")
    age = re.search(r"\b(?:aged?|ages?|between)\s*(?:of\s*)?(\d{1,2})\s*(?:[-–—]|to|and)\s*(\d{1,2})\s*(years?|months?)?", abstract, re.I)
    if age:
        low, high = map(int, age.groups()[:2])
        maximum = 60 if (age.group(3) or "").lower().startswith("month") else 5
        if low >= maximum:
            return check(EXCLUDED, age.group(), "The youngest participants are outside the approved age range.")
        if high >= maximum:
            return check(UNCLEAR, age.group(), "Mixed ages. Separate results for children under 5 are required.")
        if age.group(3):
            return check(MEETS, age.group(), "The reported age range is under 5.")
    mixed = re.search(r"\b(?:aged?|ages?)\s+\d+\s+years?,?\s+\d+\s+months?\s+to\s+(?:[5-9]|\d{2})\s+years?", abstract, re.I)
    if mixed:
        return check(UNCLEAR, mixed.group(), "Mixed ages. Separate results for children under 5 are required.")
    explicit = UNDER_FIVE.search(abstract)
    if explicit:
        sentence = next(s for s in re.split(r"(?<=[.!?])\s+", abstract) if UNDER_FIVE.search(s))
        if re.search(r"\b(?:guidelines?|recommendations?|background|prior research)\b", sentence, re.I):
            return check(UNCLEAR, sentence, "The age limit appears in background information.")
        return check(MEETS, explicit.group(), "The abstract specifies the age limit.")
    return check(UNCLEAR, reason="The abstract does not establish an eligible age range.")


def supports_age(quote):
    return age_check(quote)["status"] == MEETS


def local_checks(criteria, abstract):
    """Conservative local checks for explicit evidence, even when inference is unavailable."""
    checks = []
    for requirement in criteria:
        if UNDER_FIVE.search(requirement):
            checks.append(age_check(abstract))
            continue
        match = next((m for term in terms(requirement)
                      if (m := re.search(r"(?<!\w)" + re.escape(term) + r"(?!\w)", abstract, re.I))), None)
        if not match:
            checks.append(check(UNCLEAR, reason="No matching evidence in the abstract."))
        else:
            checks.append(check(UNCLEAR, match.group(), "A mention alone does not establish what was measured."))
    # A direct statement of the relationship is stronger evidence than isolated mentions.
    if len(criteria) == 3 and UNDER_FIVE.search(criteria[0]) and checks[0]["status"] == MEETS:
        for sentence in re.split(r"(?<=[.!?])\s+", abstract):
            if not re.search(r"\b(?:associations?|relationships?|effects?|impacts?|correlat\w*|linked|related)\b", sentence, re.I):
                continue
            if not all(any(re.search(r"(?<!\w)" + re.escape(t) + r"(?!\w)", sentence, re.I)
                           for t in terms(c) if t != "sleep") for c in criteria[1:]):
                continue
            if re.search(r"\b(?:aims? to|will|protocol|previous studies|prior research|research suggests|evidence suggests|may affect|has been linked|has been associated)\b", sentence, re.I):
                continue
            for index in (1, 2):
                checks[index] = check(MEETS, sentence, "The study describes a relationship between the two measures.")
            break
    return checks


def validated_checks(criteria, abstract, proposed):
    if not isinstance(proposed, list) or len(proposed) != len(criteria):
        raise ValueError("Expected one decision per criterion.")
    checks = []
    for item in proposed:
        if not isinstance(item, dict):
            raise ValueError("Invalid screening decision.")
        status = item.get("status")
        quote = item.get("quote", "")
        reason = item.get("reason", "")
        if status not in (MEETS, EXCLUDED, UNCLEAR) or not isinstance(quote, str) or not isinstance(reason, str):
            raise ValueError("Invalid screening decision.")
        if not quote.strip() or quote not in abstract:
            checks.append(check(UNCLEAR, reason="No verifiable abstract quotation."))
        else:
            checks.append(check(status, quote, reason[:300]))
    return checks

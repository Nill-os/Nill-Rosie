import re

RULES = {
    "gluten-free": (r"gluten[- ]free|(?:no|without|avoids?) gluten|c(?:o)?eliac",
                    r"flour|pasta|spaghetti|noodles?|bread|breadcrumbs?|panko|wheat|barley|couscous|farro|orzo|soy sauce|tortillas?|beer",
                    r"gluten[- ]free|rice|almond|coconut|corn|oat|chickpea|tapioca|buckwheat|potato|zucchini"),
    "dairy-free": (r"dairy[- ]free|(?:no|without|avoids?) dairy|vegan",
                   r"milk|buttermilk|cheese|butter|cream|half-and-half|yogh?urt|parmesan|mozzarella|cheddar|feta|ricotta|ghee|whey",
                   r"dairy[- ]free|vegan|non-?dairy|plant|coconut|almond|oat|soy|cashew|peanut|nut butter|cream of tartar|butter (?:beans?|lettuce)"),
    "no red meat": (r"red meat|(?:no|without|hardly any|don'?t eat) (?:other )?meat|pescatarian|vegetarian|vegan",
                    r"beef|steak|pork|bacon|ham|lamb|veal|sausages?|prosciutto|pancetta|chorizo|bison|venison",
                    r"vegan|plant-based|meatless|vegetarian|beefsteak tomato"),
}
ASKS = re.compile(r"\bdiets?\b|\b(?:we|i|us|they|she|he) (?:can|may|both )?\s*(?:follow|eat)\b|\bfits? us\b", re.I)
TAIL = re.compile(r"\b(?:that|which|to|for|fits?|fitting|suits?|suitable|matching|within|following|we|my|our|the)\b.*$", re.I)


def notes() -> str:
    try:
        import memory
        return "\n".join(r["content"] for r in memory.recall(kind="food"))
    except Exception:
        return ""


def rules(text: str) -> list[str]:
    return [name for name, (when, _, _) in RULES.items() if re.search(when, text, re.I)]


def conflicts(ingredients: list[str], names: list[str]) -> dict:
    out = {}
    for name in names:
        _, bad, fine = RULES[name]
        hits = [i for i in ingredients if re.search(rf"\b(?:{bad})\b", i, re.I) and not re.search(rf"\b(?:{fine})", i, re.I)]
        if hits:
            out[name] = hits
    return out


def words(query: str, names: list[str]) -> str:
    dish = re.sub(r"\brecipes?\b", "", TAIL.sub("", query), flags=re.I).strip(" ,.") or "dinner"
    return " ".join([*(n if n != "no red meat" else "fish or vegetarian" for n in names), dish, "recipe"])

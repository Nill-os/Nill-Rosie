import diet
import web
from test_recipes import recipe_page

NOTE = "Both follow this: gluten-free preferred, dairy-free, no red meat and hardly any other meat, fish is fine."


def test_rules_and_conflicts():
    names = diet.rules(NOTE)
    assert names == ["gluten-free", "dairy-free", "no red meat"] and diet.rules("likes tacos") == []
    bad = diet.conflicts(["1 cup flour", "2 tbsp butter", "1 lb ground beef", "1 cup coconut milk", "2 cups almond flour", "1 butternut squash", "salmon"], names)
    assert bad == {"gluten-free": ["1 cup flour"], "dairy-free": ["2 tbsp butter"], "no red meat": ["1 lb ground beef"]}


def test_a_personal_request_becomes_search_words():
    q = diet.words("dinner recipe that fits the diet my partner and I follow", diet.rules(NOTE))
    assert q == "gluten-free dairy-free fish or vegetarian dinner recipe"
    assert diet.ASKS.search("dinner we can eat") and not diet.ASKS.search("lentil soup")


def test_a_list_page_is_followed_and_the_diet_decides(monkeypatch):
    beef = recipe_page("Stew", 5.0, 9000).replace("0 cup thing", "1 lb beef")
    pages = {"https://a.test/collection/healthy/": '<a href="/recipes/baked-salmon/">x</a><a href="/collection/more-recipes/">y</a><a href="/privacy-policy-page/">p</a><a href="https://other.test/recipes/a-b/">z</a>',
             "https://b.test/recipe/beef-stew": beef, "https://a.test/recipes/baked-salmon/": recipe_page("Salmon", 4.5, 40)}
    asked = []
    monkeypatch.setattr(diet, "notes", lambda: NOTE)
    monkeypatch.setattr(web, "web_search", lambda q: asked.append(q) or [{"title": k, "url": k, "snippet": ""} for k in list(pages)[:2]])
    monkeypatch.setattr(web, "scrape", lambda u, **k: {"html": pages[u], "url": u, "status": 200})
    out = web.find_recipe("dinner recipe that fits our diet")
    assert out["best"]["name"] == "Salmon" and out["best"]["diet_conflicts"].startswith("none") and "gluten-free" in asked[0]
    out = web.find_recipe("beef stew")
    assert out["best"]["name"] == "Stew" and out["best"]["diet_conflicts"] == {"no red meat": ["1 lb beef"]} and asked[1] == "beef stew recipe"

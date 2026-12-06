from datetime import date
import re

from .public_telegram import PUBLIC_NEWS_METHOD, has_business_signal


# Both posts describe the same Rostec announcement, using different headlines.
SYNDICATED_POSTS = {
    "telegram:public-aeronext:2508": "telegram:public-world_of_robotics:8003",
}
PREFERRED_POSTS = frozenset(SYNDICATED_POSTS.values())


def news_digest(items):
    """Keep one visible card for the same headline within two days of its latest publication."""
    groups = []
    latest = {}
    for item in items:
        title = item["title"]
        method = next((fact["value"] for fact in item["display_facts"] if fact["label"] == "Метод извлечения"), "")
        post_id = item["id"]
        canonical = SYNDICATED_POSTS.get(post_id, post_id if post_id in PREFERRED_POSTS else None)
        if not canonical and method == PUBLIC_NEWS_METHOD and not has_business_signal(title):
            continue
        signature = canonical or tuple(re.findall(r"\w+", title.casefold().replace("ё", "е")))
        day = date.fromisoformat(item["source"]["published_at"])
        group = latest.get(signature)
        preference = (post_id in PREFERRED_POSTS, method != PUBLIC_NEWS_METHOD, bool(item["inn"]))
        if group is None or (group["day"] - day).days > 2:
            group = {"day": day, "item": item, "preference": preference, "posts": []}
            groups.append(group)
            latest[signature] = group
        elif preference > group["preference"]:
            group.update(item=item, preference=preference)
        group["posts"].append(item)
    for group in groups:
        item = group["item"]
        reprints = [post for post in group["posts"] if post["id"] != item["id"]]
        yield {
            **item,
            "related_sources": [post["source"] for post in reprints],
            "related_titles": [post["title"] for post in reprints],
        }

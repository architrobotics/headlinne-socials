"""Which voice does better, and what may be said about it in public."""

import json
from datetime import date, timedelta

import pytest

from headlinne import cli, results
from headlinne.publish.buffer import BufferClient, BufferRejected

TODAY = date(2027, 1, 31)


class Buffer:
    """Answers with each post's figures; ids it was not given are unknown."""

    def __init__(self, earned):
        self.earned = earned

    def results(self, ids):
        return {i: self.earned[i] for i in ids if i in self.earned}


def _day(root, back, voice="", *, slot="reel_1", sensitive=False):
    folder = root / (TODAY - timedelta(days=back)).isoformat()
    (folder / "published").mkdir(parents=True, exist_ok=True)
    post_id = f"{slot.replace('_', '')}x{back}"
    (folder / "published" / f"{slot}.json").write_text(
        json.dumps({"buffer": {"id": post_id}}), encoding="utf-8")
    if slot.startswith("reel"):
        (folder / "reels.json").write_text(json.dumps(
            [{"slot": slot, "voice": voice, "story": {"sensitive": sensitive}}]),
            encoding="utf-8")
    return post_id


def _account(root, puck, algieba):
    """Reels on alternate days, oldest first, with these view counts."""
    earned = {}
    for n, (p, a) in enumerate(zip(puck, algieba)):
        for voice, views, back in (("Puck", p, 2 * n + 3), ("Algieba", a, 2 * n + 2)):
            earned[_day(root, back, voice)] = {"views": views, "averageTimeWatched": 9}
    return results.collect(Buffer(earned), days=60, today=TODAY, root=root)


def test_nothing_is_called_early(tmp_path):
    posts = _account(tmp_path, [900] * 9, [100] * 9)
    assert results.verdict(posts).startswith("Too early")


def test_a_clear_lead_is_named_and_a_thin_one_is_not(tmp_path):
    ahead = _account(tmp_path / "a", range(200, 212), range(100, 112))
    assert results.verdict(ahead) == \
        "Puck is ahead on views: it beats Algieba in 100% of pairs."
    # One reel that took off does not make a winner of its voice.
    lucky = _account(tmp_path / "b", [100] * 11 + [50_000], [101] * 12)
    assert not results.verdict(lucky).startswith("Puck")
    even = _account(tmp_path / "c", range(100, 112), range(101, 113))
    assert results.verdict(even).startswith("No clear winner")


def test_new_posts_and_sad_stories_are_left_out(tmp_path):
    earned = {_day(tmp_path, back, "Puck"): {"views": 10} for back in (0, 1, 2)}
    earned[_day(tmp_path, 3, "Algieba", sensitive=True)] = {"views": 10}
    earned[_day(tmp_path, 4)] = {"views": 10}
    posts = results.collect(Buffer(earned), today=TODAY, root=tmp_path)
    assert {v: len(p) for v, p in results.by_voice(posts).items()} == \
        {"Puck": 1, "silent": 1}


def test_public_figures_never_carry_the_real_ones(tmp_path):
    earned = {_day(tmp_path, 2, "Puck"): {"views": 4321, "reach": 3210},
              _day(tmp_path, 3, "Algieba"): {"views": 8642, "reach": 6420},
              _day(tmp_path, 4, slot="story_card"): {"views": 777, "saves": 13}}
    posts = results.collect(Buffer(earned), today=TODAY, root=tmp_path)
    public = results.summary(posts, private=True)
    text = json.dumps(public) + results.as_table(public)
    for real in ("4321", "3210", "8642", "6420", "777", "13"):
        assert real not in text
    assert public["voices"]["Algieba"]["views"] == pytest.approx(1.33)
    assert "saves" not in public["formats"]["story card"]    # nothing to set it against
    assert results.summary(posts, private=False)["voices"]["Puck"]["views"] == 4321


def test_the_github_run_hides_figures_and_saves_a_summary(tmp_path, monkeypatch, capsys):
    earned = {_day(tmp_path, 2, "Puck"): {"views": 4321},
              _day(tmp_path, 3, "Algieba"): {"views": 8642}}
    page, kept = tmp_path / "page.md", tmp_path / "results.json"
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(page))
    monkeypatch.setattr("headlinne.publish.BufferClient", lambda: Buffer(earned))
    monkeypatch.setattr(results, "CONTENT_DIR", tmp_path)
    monkeypatch.setattr(results, "STATE_DIR", tmp_path)
    monkeypatch.setattr(results, "today_ist", lambda: TODAY)
    assert cli.main(["results", "--save"]) == 0
    for text in (capsys.readouterr().out, page.read_text("utf-8"), kept.read_text("utf-8")):
        assert "Puck" in text and "4321" not in text and "8642" not in text


def test_one_deleted_post_does_not_hide_the_rest(monkeypatch):
    client, asked = BufferClient(token="x"), []

    def answer(query, _variables):
        asked.append(query)
        if "gone" in query:
            raise BufferRejected("GraphQL errors: post not found")
        ids = [part.split('"')[0] for part in query.split('id: "')[1:]]
        return {"data": {f"p{n}": {"id": i, "metrics": [{"type": "views", "value": 5}]}
                         for n, i in enumerate(ids)}}

    monkeypatch.setattr(client, "_graphql", answer)
    ids = [f"post{n}" for n in range(30)]
    got = client.results([*ids[:7], "gone", *ids[7:], 'bad" id'])
    assert got == {i: {"views": 5.0} for i in ids}
    assert max(q.count("post(input") for q in asked) <= 30


def test_a_refused_key_is_not_asked_for_ever(monkeypatch):
    client, asked = BufferClient(token="x"), []

    def refuse(query, _variables):
        asked.append(query)
        raise BufferRejected("HTTP 401 from Buffer")

    monkeypatch.setattr(client, "_graphql", refuse)
    with pytest.raises(BufferRejected):
        client.results([f"post{n}" for n in range(60)])
    assert len(asked) <= 13

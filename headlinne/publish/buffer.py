"""Publish X (Twitter), LinkedIn, Instagram and YouTube through Buffer's GraphQL API.

Buffer exposes a single GraphQL endpoint at https://api.buffer.com. We use the
createPost mutation with a typed input. Buffer has exactly two scheduling modes:

  - customScheduled + dueAt  -> Buffer publishes the post at a specific UTC time.
  - addToQueue               -> Buffer drops it in the next free queue slot.

There is no "publish now" mode. To publish immediately (when a cron-job.org
trigger fires at the slot time, or in trigger mode), we therefore use
customScheduled with a dueAt a couple of minutes in the future, which Buffer
sends out right away. A small cushion avoids "time in the past" rejections from
clock differences.

Images (for Instagram carousels and any image post) are passed as an ordered
`assets` list, each entry being `{ image: { url } }`. Buffer does not accept file
uploads, so every image URL must be publicly reachable. Several image URLs on one
Instagram post become a carousel, in the order given. See publish.image_host for
how the rendered slides are turned into public URLs.

The API returns HTTP 200 with typed error objects for most problems, but a
malformed request (for example an unknown enum value) comes back as HTTP 400, so
we surface both. Note: the Buffer API cannot edit or delete a post once created,
so we only create when we intend to publish.
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone

import requests

from ..config import (BUFFER_API_URL, BUFFER_FIRST_COMMENT,
                      INSTAGRAM_CAPTION_LIMIT, SECRETS)
from ..logging_setup import get_logger

log = get_logger("publish.buffer")

# Buffer has no immediate-publish mode, so "now" posts are scheduled this many
# minutes ahead with customScheduled. Small enough to feel immediate, large
# enough to clear clock skew and any minimum lead time.
_IMMEDIATE_LEAD_MINUTES = 2


def _immediate_due_at() -> str:
    """A dueAt a short moment from now, in Buffer's UTC format."""
    when = datetime.now(timezone.utc) + timedelta(minutes=_IMMEDIATE_LEAD_MINUTES)
    return when.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _error_detail(body) -> str:
    """Pull a human-readable message out of a GraphQL error body, if present."""
    if isinstance(body, dict) and body.get("errors"):
        return "; ".join(e.get("message", str(e)) for e in body["errors"])
    return ""

_CREATE_POST = """
mutation CreatePost($input: CreatePostInput!) {
  createPost(input: $input) {
    ... on PostActionSuccess {
      post { id status dueAt assets { id mimeType } }
    }
    ... on MutationError {
      message
    }
  }
}
""".strip()

_SEARCH_AUDIO = """
query SearchAudio($input: SearchInstagramAudioInput!) {
  searchInstagramAudio(input: $input) {
    __typename
    ... on SearchInstagramAudioSuccess {
      audio { id title displayArtist duration type }
    }
    ... on ChannelRefreshRequired { message }
  }
}
""".strip()

_ORGANIZATIONS = "query Organizations { account { organizations { id } } }"

_CHANNELS = """
query Channels($input: ChannelsInput!) {
  channels(input: $input) { id service isDisconnected isLocked }
}
""".strip()

# One post's results, asked for once per post inside a single request.
_POST_RESULTS = ('{alias}: post(input: {{ id: "{id}" }}) '
                 "{{ id metrics {{ type value }} metricsUpdatedAt }}")
_ALIASES = 25                            # Buffer allows 30 in a request

_MAX_RETRIES = 4


class BufferError(RuntimeError):
    pass


class BufferRejected(BufferError):
    """Buffer read the request and said no, so nothing was posted."""


# --------------------------------------------------------------------------- #
# First comment (a paid Buffer feature)
# --------------------------------------------------------------------------- #
def _is_paid_feature_error(message: str) -> bool:
    low = (message or "").lower()
    return "paid plan" in low or "upgrade" in low


def _has_first_comment(input_obj: dict) -> bool:
    return bool(input_obj.get("metadata", {})
                .get("instagram", {})
                .get("firstComment", "").strip())


def _without_first_comment(metadata: dict | None) -> dict | None:
    if not metadata or "instagram" not in metadata:
        return metadata
    trimmed = {**metadata, "instagram": {k: v for k, v
                                         in metadata["instagram"].items()
                                         if k != "firstComment"}}
    return trimmed


def _append_tags(text: str, input_obj: dict) -> str:
    """Move a rejected first comment onto the end of the caption.

    The hashtags still work from there. All the first comment ever bought was a
    tidier-looking caption, and the opening line, which is the part Instagram
    indexes for search, is untouched either way.
    """
    tags = (input_obj.get("metadata", {}).get("instagram", {})
            .get("firstComment", "").strip())
    if not tags or tags in text:
        return text
    return f"{text}\n\n{tags}"[:INSTAGRAM_CAPTION_LIMIT]


def apply_first_comment_policy(caption: str, first_comment: str) -> tuple[str, str]:
    """Decide up front where the hashtag long tail goes.

    Returns ``(caption, first_comment)``. When first comments are off (the
    default, since they need a paid Buffer plan) the tags are folded into the
    caption here, so the normal path never depends on a feature the account may
    not have.
    """
    tags = (first_comment or "").strip()
    if not tags:
        return caption, ""
    if BUFFER_FIRST_COMMENT:
        return caption, tags
    if tags in caption:
        return caption, ""
    return f"{caption}\n\n{tags}"[:INSTAGRAM_CAPTION_LIMIT], ""


class BufferClient:
    def __init__(self, token: str | None = None, endpoint: str = BUFFER_API_URL):
        self.token = token or SECRETS.buffer_token
        self.endpoint = endpoint

    def _headers(self) -> dict:
        if not self.token:
            raise BufferError("BUFFER_ACCESS_TOKEN is not set.")
        return {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.token}",
        }

    def _graphql(self, query: str, variables: dict) -> dict:
        payload = json.dumps({"query": query, "variables": variables})
        last_err: Exception | None = None
        for attempt in range(1, _MAX_RETRIES + 1):
            try:
                resp = requests.post(self.endpoint, headers=self._headers(),
                                     data=payload, timeout=30)
            except requests.RequestException as exc:
                # Network-level problem: transient, so retry with backoff.
                last_err = exc
                self._backoff(attempt, exc)
                continue

            # Parse the body even on an error status: GraphQL puts the real
            # message (e.g. a missing required field) in the body of a 400.
            try:
                body = resp.json()
            except ValueError:
                body = None
            detail = _error_detail(body) or (resp.text or "").strip()[:300]

            if resp.status_code == 429:
                last_err = BufferError("rate limited (429)")
                self._backoff(attempt, last_err)
                continue
            if 400 <= resp.status_code < 500:
                # Client error (bad request, auth, not found). This is
                # deterministic, so do not retry, and surface Buffer's reason.
                raise BufferRejected(f"HTTP {resp.status_code} from Buffer: "
                                     f"{detail or 'no detail provided'}")
            if resp.status_code >= 500:
                last_err = BufferError(f"HTTP {resp.status_code} from Buffer: {detail}")
                self._backoff(attempt, last_err)
                continue

            if body is None:
                raise BufferError("empty or non-JSON response from Buffer")
            if body.get("errors"):
                raise BufferRejected(f"GraphQL errors: {_error_detail(body)}")
            return body
        raise BufferError(f"Buffer request failed after {_MAX_RETRIES} attempts: {last_err}")

    def results(self, post_ids: list[str]) -> dict[str, dict[str, float]]:
        """What each sent post has earned so far, by post id: views, reach and so on.

        Buffer collects these once a day, so a new post has none for about a day.
        One post it no longer knows fails the whole request, so a refused batch is
        halved until the bad one is alone.
        """
        out: dict[str, dict[str, float]] = {}
        post_ids = [p for p in post_ids if p.isalnum()]
        batches = [post_ids[i:i + _ALIASES] for i in range(0, len(post_ids), _ALIASES)]
        refused = 0
        while batches:
            batch = batches.pop(0)
            query = "query Results { " + " ".join(
                _POST_RESULTS.format(alias=f"p{n}", id=post_id)
                for n, post_id in enumerate(batch)) + " }"
            try:
                data = self._graphql(query, {}).get("data") or {}
            except BufferRejected as exc:
                refused += 1
                if refused > 12:         # not one bad post: the key or the query
                    raise
                if len(batch) == 1:
                    log.warning("no results for %s: %s", batch[0], exc)
                else:
                    half = len(batch) // 2
                    batches[:0] = [batch[:half], batch[half:]]
                continue
            for post in data.values():
                if post and post.get("metrics"):
                    out[post["id"]] = {m["type"]: float(m["value"] or 0)
                                       for m in post["metrics"]}
        return out

    @staticmethod
    def _backoff(attempt: int, exc: Exception) -> None:
        if attempt >= _MAX_RETRIES:
            return
        wait = min(2 ** attempt, 20)
        log.warning("Buffer attempt %d/%d failed: %s (retry in %ss)",
                    attempt, _MAX_RETRIES, exc, wait)
        time.sleep(wait)

    def create_post(self, *, channel_id: str, text: str,
                    image_urls: list[str] | None = None,
                    video_url: str | None = None,
                    thumbnail_offset_ms: int | None = None,
                    due_at_utc: str | None = None,
                    metadata: dict | None = None) -> dict:
        """Create a post on a channel.

        Pass image_urls to attach images (several become an Instagram carousel,
        in order), or video_url for a single video asset. Schedules the post if
        due_at_utc is given, otherwise publishes immediately.
        """
        if not channel_id:
            raise BufferError("channel_id is empty (check BUFFER_CHANNEL_ID_*).")
        if video_url and image_urls:
            raise BufferError("a post carries either images or a video, not both.")
        input_obj: dict = {
            "text": text,
            "channelId": channel_id,
            "schedulingType": "automatic",
        }
        if video_url:
            # Buffer's asset list takes exactly one media kind per entry. The
            # thumbnail offset picks which frame becomes the cover, which is what
            # shows in the Reels tab and the profile grid.
            asset: dict = {"url": video_url}
            if thumbnail_offset_ms is not None:
                asset["metadata"] = {"thumbnailOffset": int(thumbnail_offset_ms)}
            input_obj["assets"] = [{"video": asset}]
        elif image_urls:
            input_obj["assets"] = [{"image": {"url": u}} for u in image_urls if u]
        if metadata:
            input_obj["metadata"] = metadata
        # Buffer has no "now" mode, so an immediate post is customScheduled a
        # couple of minutes ahead. A given due time is used as-is.
        input_obj["mode"] = "customScheduled"
        input_obj["dueAt"] = due_at_utc or _immediate_due_at()

        body = self._graphql(_CREATE_POST, {"input": input_obj})
        result = body.get("data", {}).get("createPost", {})
        post = result.get("post")
        if not post:
            message = result.get("message", "unknown Buffer error")
            # Buffer rejects the entire post when a paid-only field is present
            # rather than ignoring the field. Losing a day's post over a
            # formatting nicety is the wrong trade, so drop it and try again.
            if _is_paid_feature_error(message) and _has_first_comment(input_obj):
                log.warning("Buffer rejected the first comment (%s). Retrying "
                            "without it.", message)
                return self.create_post(
                    channel_id=channel_id, text=_append_tags(text, input_obj),
                    image_urls=image_urls, video_url=video_url,
                    thumbnail_offset_ms=thumbnail_offset_ms,
                    due_at_utc=due_at_utc,
                    metadata=_without_first_comment(metadata))
            raise BufferRejected(message)
        log.info("Buffer post created id=%s status=%s due=%s assets=%d",
                 post.get("id"), post.get("status"), post.get("dueAt"),
                 len(post.get("assets") or []))
        return post

    # -- convenience wrappers bound to the configured channels --
    def post_twitter(self, text: str, due_at_utc: str | None = None,
                     image_urls: list[str] | None = None) -> dict:
        return self.create_post(channel_id=SECRETS.buffer_channel_x, text=text,
                                image_urls=image_urls, due_at_utc=due_at_utc)

    def post_linkedin(self, text: str, due_at_utc: str | None = None) -> dict:
        return self.create_post(channel_id=SECRETS.buffer_channel_linkedin, text=text,
                                due_at_utc=due_at_utc)

    @staticmethod
    def _instagram_metadata(post_type: str, first_comment: str = "") -> dict:
        """Channel metadata for an Instagram post.

        `type` is required by Buffer (post, story or reel), as is
        shouldShareToFeed, which we always set true: a reel that is not shared to
        the feed only exists in the Reels tab and never reaches the profile grid.

        `firstComment` is where the long tail of hashtags goes. Instagram treats
        tags in the first comment the same way it treats tags in the caption,
        while the visible caption stays readable, which matters now that caption
        text is what powers Instagram's own search.
        """
        meta: dict = {"type": post_type, "shouldShareToFeed": True}
        if first_comment.strip():
            meta["firstComment"] = first_comment.strip()
        return {"instagram": meta}

    def post_instagram(self, image_urls: list[str], caption: str,
                       due_at_utc: str | None = None,
                       first_comment: str = "") -> dict:
        """Publish an Instagram feed post. Two or more images make a carousel, in
        the order given. Instagram allows 2 to 10 images in a carousel.
        """
        if not image_urls:
            raise BufferError("Instagram post needs at least one image URL.")
        if len(image_urls) > 10:
            raise BufferError(f"Instagram carousel allows up to 10 images, got {len(image_urls)}.")
        return self.create_post(channel_id=SECRETS.buffer_channel_instagram,
                                text=caption, image_urls=image_urls,
                                due_at_utc=due_at_utc,
                                metadata=self._instagram_metadata("post",
                                                                  first_comment))

    def find_music(self, query: str, *, pick: int = 0,
                   volume: int = 12, min_seconds: float = 30) -> dict | None:
        """A licensed track from Instagram's library, ready to attach.

        `pick` rotates through the first few results so a week of reels does not
        share one song. Returns None for any problem at all: music is a garnish,
        and no failure to find some may cost the day its reel.
        """
        try:
            body = self._graphql(_SEARCH_AUDIO, {"input": {
                "channelId": SECRETS.buffer_channel_instagram,
                "audioType": "music", "query": query}})
        except BufferError as exc:
            log.warning("no music: the audio search failed (%s)", exc)
            return None
        result = (body.get("data") or {}).get("searchInstagramAudio") or {}
        if result.get("__typename") == "ChannelRefreshRequired":
            log.warning("no music: Instagram's library needs the Buffer channel "
                        "to be connected through Facebook, not an Instagram "
                        "login. Reconnect it in Buffer, then this works.")
            return None
        tracks = [a for a in result.get("audio") or []
                  if a.get("id") and (a.get("duration") or 0) >= min_seconds * 1000]
        if not tracks:
            log.warning("no music: nothing usable for %r", query)
            return None
        track = tracks[pick % min(len(tracks), 5)]
        log.info("music: %r by %s", track.get("title"), track.get("displayArtist"))
        audio = {"audioId": track["id"], "title": track.get("title") or "",
                 "duration": track["duration"], "type": track.get("type") or "music",
                 "audioVolume": max(0, min(100, int(volume))), "videoVolume": 100}
        if track.get("displayArtist"):
            audio["displayArtist"] = track["displayArtist"]
        return audio

    def post_instagram_reel(self, video_url: str, caption: str,
                            due_at_utc: str | None = None,
                            first_comment: str = "",
                            thumbnail_offset_ms: int = 1200,
                            audio: dict | None = None) -> dict:
        """Publish an Instagram Reel from a public MP4 URL.

        `audio` is a track from find_music. If Buffer turns the post down with
        one attached, it goes out again without: only on a clear refusal, since
        after a timeout the first attempt may have gone through.

        The default thumbnail offset lands just over a second in, by which point
        the hook text has finished animating on, so the cover frame reads as a
        designed still rather than as a half-drawn one.
        """
        if not video_url:
            raise BufferError("Instagram reel needs a video URL.")
        metadata = self._instagram_metadata("reel", first_comment)
        post = dict(channel_id=SECRETS.buffer_channel_instagram, text=caption,
                    video_url=video_url, thumbnail_offset_ms=thumbnail_offset_ms,
                    due_at_utc=due_at_utc)
        if audio:
            with_music = {"instagram": {**metadata["instagram"], "audio": audio}}
            try:
                return self.create_post(**post, metadata=with_music)
            except BufferRejected as exc:
                log.warning("Buffer refused the reel with music (%s), "
                            "publishing it without.", exc)
        return self.create_post(**post, metadata=metadata)

    def find_channel(self, service: str) -> str:
        """The id of the one channel connected for a network, e.g. "youtube".

        Two of them is an error rather than a guess: a video on the wrong
        channel is public before anyone notices.
        """
        account = (self._graphql(_ORGANIZATIONS, {}).get("data") or {}).get("account") or {}
        found = []
        for org in account.get("organizations") or []:
            body = self._graphql(_CHANNELS, {"input": {"organizationId": org["id"]}})
            found += [c for c in (body.get("data") or {}).get("channels") or []
                      if c.get("service") == service]
        usable = [c for c in found
                  if not c.get("isDisconnected") and not c.get("isLocked")]
        if len(usable) == 1:
            return usable[0]["id"]
        if usable:
            raise BufferError(f"Buffer has {len(usable)} {service} channels. Set "
                              f"BUFFER_CHANNEL_ID_{service.upper()} to choose one.")
        raise BufferError(f"the {service} channel in Buffer is disconnected or locked, "
                          "reconnect it there." if found else
                          f"no {service} channel is connected in Buffer.")

    def post_youtube_short(self, video_url: str, title: str, description: str,
                           category_id: str, due_at_utc: str | None = None) -> dict:
        """Publish a vertical video as a public YouTube Short.

        No cover frame is sent: Buffer takes one for Instagram, TikTok and
        Pinterest only, so YouTube picks its own.
        """
        if not video_url:
            raise BufferError("YouTube needs a video URL.")
        return self.create_post(
            channel_id=SECRETS.buffer_channel_youtube or self.find_channel("youtube"),
            text=description, video_url=video_url, due_at_utc=due_at_utc,
            metadata={"youtube": {"type": "short", "title": title,
                                  "categoryId": category_id, "privacy": "public",
                                  "madeForKids": False}})


def build_caption(caption: str, hashtags: list[str]) -> str:
    """Combine the caption text and hashtags into one Instagram caption."""
    tags = " ".join("#" + str(h).lstrip("#").replace(" ", "") for h in hashtags if str(h).strip())
    full = caption.strip()
    if tags:
        full = f"{full}\n\n{tags}"
    return full[:INSTAGRAM_CAPTION_LIMIT]
"""Offline test priameho nahravania na YouTube (falosny Buffer aj YouTube, ziadna siet).
python -X utf8 orbit/tests/test_youtube.py"""
import copy, datetime as dt, json, os, sys, tempfile, types, unittest

ORBIT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ORBIT)
sys.path.insert(0, os.path.dirname(ORBIT))
import publish as P      # noqa: E402
import yt_direct as Y    # noqa: E402

KEYS = {k: "x" for k in Y.KLUCE}


def iso(days):
    return (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S.000Z")


class Resp:
    def __init__(self, data=None, status=200, headers=None):
        self.data, self.status_code, self.headers, self.content = data or {}, status, headers or {}, b"mp4"

    def json(self):
        return self.data

    def raise_for_status(self):
        pass


class T(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        for n in ("PUB", "FEED", "QUEUE"):
            self.patch(P, n, os.path.join(d.name, n + ".json"))
        self.buffer, self.uploads, self.titles, self.channel = [], [], [], P.YT_CHANNEL
        self.yt_reject, self.put_fail = True, False
        pb = types.ModuleType("push_to_buffer")
        pb.YT_CATEGORY = "27"
        pb.load_cfg = lambda: {"buffer_token": "t", "buffer_channels": [{"id": "1", "service": "youtube"}, {"id": "2", "service": "instagram"}]}
        pb.create_post = self.create_post
        self.patch(sys.modules, "push_to_buffer", pb, item=True)
        for n in ("get", "post", "put"):
            self.patch(Y.requests, n, getattr(self, n))
        self.patch(Y.time, "sleep", lambda s: None)
        old = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(old)))
        os.environ.update(KEYS)

    def patch(self, obj, name, val, item=False):
        if item:
            had, old = name in obj, obj.get(name)
            obj[name] = val
            self.addCleanup(lambda: obj.__setitem__(name, old) if had else obj.pop(name, None))
        else:
            self.addCleanup(setattr, obj, name, getattr(obj, name))
            setattr(obj, name, val)

    def create_post(self, token, svc, *a):
        self.buffer.append(svc)
        return (False, "not available on the Free plan") if svc == "youtube" and self.yt_reject else (True, "")

    def get(self, url, **k):
        if url.endswith("/channels"):
            return Resp({"items": [{"id": self.channel, "snippet": {"title": "K"}, "contentDetails": {"relatedPlaylists": {"uploads": "U"}}}]})
        if url.endswith("/playlistItems"):
            self.assertEqual(k["params"]["maxResults"], 25)
            return Resp({"items": [{"snippet": {"title": t, "resourceId": {"videoId": "old"}}} for t in self.titles]})
        return Resp()

    def post(self, url, **k):
        if "oauth2" in url:
            return Resp({"access_token": "a"})
        self.uploads.append(json.loads(k["data"]))
        return Resp(headers={"Location": "http://up"})

    def put(self, url, **k):
        if self.put_fail:
            raise Y.requests.ConnectionError()
        return Resp({"id": "new"})

    def pub(self, days, services=("tiktok", "instagram")):
        pub = {"erta_ale": {"no": 50, "services": list(services), "due": iso(days), "video": "http://v", "tiktok": "http://t"}}
        P.save(P.FEED, {"episodes": {"50": {"due": "povodne"}}})
        return pub

    def run_(self, pub):
        before = (pub["erta_ale"]["due"], P.load(P.FEED, None))
        rc = P.publish("erta_ale", pub, False)
        return rc, pub["erta_ale"], before == (pub["erta_ale"]["due"], P.load(P.FEED, None))

    def test_future_goes_private_with_publish_at(self):
        rc, e, same = self.run_(self.pub(1))
        self.assertEqual((rc, same, self.buffer, e["yt_id"]), (0, True, [], "new"))
        self.assertIn("youtube", e["services"])
        s = self.uploads[0]
        title, caption = P.texts(json.load(open(os.path.join(ORBIT, "specs", "erta_ale.json"), encoding="utf-8")))
        self.assertEqual((s["snippet"]["title"], s["snippet"]["description"], s["snippet"]["categoryId"]), (title, caption, "27"))
        self.assertEqual((s["status"]["privacyStatus"], s["status"]["selfDeclaredMadeForKids"]), ("private", False))
        self.assertEqual(s["status"]["publishAt"][:19], e["due"][:19])

    def test_backfill_past_due_skips_buffer_and_keeps_due_and_feed(self):
        rc, e, same = self.run_(self.pub(-1))
        self.assertEqual((rc, same, self.buffer), (0, True, []))
        self.assertEqual(self.uploads[0]["status"]["privacyStatus"], "public")

    def test_older_than_7_days_untouched(self):
        rc, e, same = self.run_(self.pub(-8))
        self.assertEqual((rc, same, self.buffer, self.uploads), (0, True, [], []))

    def test_wrong_channel(self):
        self.channel = "UCother"
        rc, e, same = self.run_(self.pub(-1))
        self.assertEqual((rc, same, self.uploads, e["services"]), (1, True, [], ["tiktok", "instagram"]))

    def test_same_title_not_uploaded_again(self):
        self.titles = [P.texts(json.load(open(os.path.join(ORBIT, "specs", "erta_ale.json"), encoding="utf-8")))[0]]
        rc, e, same = self.run_(self.pub(-1))
        self.assertEqual((rc, self.uploads, e["yt_id"]), (0, [], "old"))

    def test_unclear_upload_never_falls_back_to_buffer(self):
        self.put_fail = True
        pub = self.pub(1)
        rc, e, same = self.run_(pub)
        self.assertEqual((rc, same, e["yt_nejasne"], self.buffer), (1, True, True, []))
        self.run_(pub)
        self.assertEqual(self.buffer, [])

    def test_direct_goes_first_buffer_not_asked(self):
        self.yt_reject = False
        rc, e, same = self.run_(self.pub(1))
        self.assertEqual((rc, self.buffer, len(self.uploads)), (0, [], 1))

    def test_clear_refusal_falls_back_to_buffer(self):
        self.yt_reject, self.channel = False, "UCother"
        rc, e, same = self.run_(self.pub(1))
        self.assertEqual((rc, same, self.buffer, self.uploads, "yt_id" in e), (0, True, ["youtube"], [], False))
        self.assertIn("youtube", e["services"])

    def test_new_episode_instagram_via_buffer_youtube_direct(self):
        rc, e, same = self.run_(self.pub(1, services=()))
        self.assertEqual((rc, self.buffer, len(self.uploads), sorted(e["services"])), (0, ["instagram"], 1, ["instagram", "tiktok", "youtube"]))

    def test_without_secrets_as_before(self):
        for k in KEYS:
            del os.environ[k]
        pub = self.pub(-1)
        due = pub["erta_ale"]["due"]
        rc, e, same = self.run_(pub)
        self.assertEqual((rc, self.buffer, self.uploads), (1, ["youtube"], []))
        self.assertNotEqual(e["due"], due)
        self.assertEqual(P.load(P.FEED, None)["episodes"]["50"]["due"], e["due"])

    def test_retry_of_050_and_051_keeps_dues(self):
        pub = self.pub(-1)
        pub["mount_nyiragongo"] = dict(copy.deepcopy(pub["erta_ale"]), no=51, due=iso(0.5))
        dues = [e["due"] for e in pub.values()]
        P.save(P.PUB, pub)
        self.patch(sys, "argv", ["publish.py", "--retry"])
        with self.assertRaises(SystemExit) as x:
            P.main()
        new = P.load(P.PUB, {})
        self.assertEqual((x.exception.code, [e["due"] for e in new.values()], len(self.uploads), self.buffer), (0, dues, 2, []))
        self.assertEqual(P.load(P.FEED, None), {"episodes": {"50": {"due": "povodne"}}})


if __name__ == "__main__":
    unittest.main()

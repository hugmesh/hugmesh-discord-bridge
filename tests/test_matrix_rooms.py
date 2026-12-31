import asyncio, os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from hugmesh_discord_bridge import matrix
from hugmesh_discord_bridge.matrix import Matrix


class Fake(Matrix):
    def __init__(self, answers):
        super().__init__(None, None)
        self.answers = answers

    async def call(self, method, path, body=None):
        return self.answers.get(path, (404, {}))


class RoomsTest(unittest.TestCase):
    def test_joined_and_public_rooms_once_each_without_spaces(self):
        m = Fake({"/joined_rooms": (200, {"joined_rooms": ["!a:x", "!b:x", "!c:x"]}),
                  "/publicRooms": (200, {"chunk": [
                      {"room_id": "!a:x", "name": "General", "canonical_alias": "#general:x"},
                      {"room_id": "!p:x", "canonical_alias": "#lobby:x"},
                      {"room_id": "!s:x", "name": "All rooms", "room_type": "m.space"}]}),
                  "/rooms/%21b%3Ax/state/m.room.name": (200, {"name": "Art"})})
        self.assertEqual(asyncio.run(m.rooms()), [
            {"id": "!c:x", "name": "!c:x", "alias": None, "joined": True},
            {"id": "!p:x", "name": "#lobby:x", "alias": "#lobby:x", "joined": False},
            {"id": "!b:x", "name": "Art", "alias": None, "joined": True},
            {"id": "!a:x", "name": "General", "alias": "#general:x", "joined": True}])

    def test_no_answer_is_not_an_empty_list(self):
        self.assertIsNone(asyncio.run(Fake({"/joined_rooms": (200, {"joined_rooms": []})}).rooms()))


class RetryTest(unittest.TestCase):
    def send(self, *answers):
        tried = []
        class M(Matrix):
            async def call(self, method, path, body=None, as_user=None):
                tried.append(path)
                return answers[min(len(tried), len(answers)) - 1]
        old, matrix.RETRY_AFTER = matrix.RETRY_AFTER, (0, 0, 0)
        try:
            return asyncio.run(M(None, None).send("!a:x", {})), tried
        finally:
            matrix.RETRY_AFTER = old

    def test_a_failing_homeserver_is_tried_again_with_the_same_id(self):
        got, tried = self.send((500, {}), (0, {}), (200, {"event_id": "$e"}))
        self.assertEqual((got, len(tried), len(set(tried))), ("$e", 3, 1))

    def test_a_refusal_is_final_and_retries_end(self):
        got, tried = self.send((403, {}))
        self.assertEqual((got, len(tried)), (None, 1))
        got, tried = self.send((500, {}))
        self.assertEqual((got, len(tried)), (None, 4))


if __name__ == "__main__":
    unittest.main()

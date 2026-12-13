import base64
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from cli_anything.wechat.core.protocol import checked_photos
from cli_anything.wechat.core.request import Refused
from cli_anything.wechat.utils.photo import album, selection
from cli_anything.wechat.utils.watch import row_keys


def rows(texts):
    return [Mock(**{"get_name.return_value": text, "y": i}) for i, text in enumerate(texts)]


class PhotoTests(unittest.TestCase):
    def test_single_group_and_question_scope(self):
        texts = ["Image", "分隔"] + ["Image"] * 5
        for question in ("这五张图依次是什么？", "帮我总结", "图片说了啥", "/ask", "compare the photos"):
            self.assertEqual(selection(texts, question), list(range(2, 7)))
        self.assertEqual(selection(texts, "这张照片怎么样"), [6])
        self.assertEqual(selection(texts, "明天天气怎样"), [])
        self.assertEqual(selection(["Image"], "给你了"), [0])
        self.assertEqual(selection(texts + ["无关消息"], "帮我总结"), [])
        self.assertEqual(selection(texts + ["无关消息"], "刚才的五张图片呢"), list(range(2, 7)))
        self.assertEqual(selection(texts + ["无关消息"] * 20, "刚才的五张图片呢"), [])
        self.assertEqual(selection(["Image"]*9, "照片"), list(range(9)))
        with self.assertRaises(Refused):
            selection(["Image"]*10, "照片")

    def test_host_photo_bounds(self):
        png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")
        def encode(data):
            return base64.b64encode(data).decode()
        encoded = encode(png)
        self.assertEqual(checked_photos([encoded] * 5), (png,)*5)
        huge = encode(png[:16]+b"\xff"*8+png[24:])
        for bad in (None, [123], ["!"], ["file:///tmp/a"], [huge], [encoded]*10, [encode(png[:-1])]):
            with self.assertRaises(Refused):
                checked_photos(bad)
        with patch("cli_anything.wechat.core.protocol.ALBUM_LIMIT", len(png)):
            with self.assertRaises(Refused):
                checked_photos([encoded, encoded])

    @patch("cli_anything.wechat.utils.photo.rectangle", side_effect=lambda w, r: SimpleNamespace(y=r.y))
    @patch("cli_anything.wechat.utils.photo.copy_photo", side_effect=lambda w, r: bytes([r.y]))
    def test_order_with_interleaved_time_and_new_text(self, copy, rect):
        first = rows(["旧甲", "旧乙", "Image", "Image", "Image", "Image", "Image", "/ask 五张图"])
        watch = Mock(row_key=b"key")
        watch.rows = row_keys(first, watch.row_key)
        watch.snapshot.return_value = first[1:4] + rows(["23:18"]) + first[4:] + rows(["有人插话"])
        self.assertEqual(album(watch, first[:-1], "五张图"), [bytes([i]) for i in range(2, 7)])
        self.assertEqual(copy.call_count, 5)
        watch.snapshot.return_value = rows(["其他内容", "Image", "/ask 五张图"])
        with self.assertRaises(Refused):
            album(watch, first[:-1], "五张图")
        self.assertEqual(copy.call_count, 5)

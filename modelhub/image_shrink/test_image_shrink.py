import base64
import io

from PIL import Image

import image_shrink as shrink


def data_url(size, mode="RGB", fmt="PNG"):
    buf = io.BytesIO()
    Image.new(mode, size, "white").save(buf, fmt)
    return f"data:image/{fmt.lower()};base64,{base64.b64encode(buf.getvalue()).decode()}"


def size_of(url):
    return Image.open(io.BytesIO(base64.b64decode(url.split(",", 1)[1]))).size


def test_small_image_untouched():
    url = data_url((800, 600))
    assert shrink.shrink_data_url(url) is url


def test_huge_image_fits_limits_and_keeps_aspect():
    w, h = size_of(shrink.shrink_data_url(data_url((5648, 5608), "RGBA")))
    assert max(w, h) <= shrink.MAX_SIDE
    assert w * h <= shrink.MAX_PIXELS
    assert abs(w / h - 5648 / 5608) < 0.01


def test_tall_screenshot_limited_by_pixels():
    w, h = size_of(shrink.shrink_data_url(data_url((1200, 9000))))
    assert h <= shrink.MAX_SIDE and w * h <= shrink.MAX_PIXELS


def test_non_image_and_broken_data_left_alone():
    assert shrink.shrink_data_url("https://x/y.png") == "https://x/y.png"
    assert shrink.shrink_data_url("data:image/png;base64,bm90IGFuIGltYWdl") == "data:image/png;base64,bm90IGFuIGltYWdl"


def test_filter_inlet_rewrites_dict_and_str_image_urls():
    big = data_url((5000, 5000))
    body = {"messages": [
        {"role": "user", "content": [{"type": "text", "text": "hi"},
                                     {"type": "image_url", "image_url": {"url": big, "detail": "high"}}]},
        {"role": "user", "content": [{"type": "image_url", "image_url": big}]},
        {"role": "assistant", "content": "plain"},
    ]}
    out = shrink.Filter().inlet(body)
    first = out["messages"][0]["content"][1]["image_url"]
    assert first["detail"] == "high" and max(size_of(first["url"])) <= shrink.MAX_SIDE
    assert max(size_of(out["messages"][1]["content"][0]["image_url"])) <= shrink.MAX_SIDE
    assert out["messages"][2]["content"] == "plain"

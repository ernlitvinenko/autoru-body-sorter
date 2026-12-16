from auto_ru_photo_parser.extract import (
    listing_id_from_url,
    normalize_photo_url,
    photo_key,
)


def test_normalize_photo_url_sets_orig():
    url = "//avatars.avto.ru/get-autoru-vos/5236873/hash/320x240"
    assert normalize_photo_url(url) == "https://avatars.avto.ru/get-autoru-vos/5236873/hash/orig"

    sized = "https://photo.auto.ru/photo/get-autoru-vos/1778/sign/1200x900?foo=1"
    assert normalize_photo_url(sized, "800x600") == (
        "https://photo.auto.ru/photo/get-autoru-vos/1778/sign/800x600"
    )


def test_photo_key_ignores_size():
    first = normalize_photo_url("//avatars.mds.yandex.net/get-autoru-vos/1/abc/456x342")
    second = normalize_photo_url("//avatars.mds.yandex.net/get-autoru-vos/1/abc/1200x900")
    assert photo_key(first) == photo_key(second)


def test_listing_id_from_url():
    url = "https://auto.ru/cars/used/sale/audi/a4/1161154841-bd0d78ee/"
    assert listing_id_from_url(url) == "1161154841"
    assert listing_id_from_url("https://auto.ru/cars/all/") is None

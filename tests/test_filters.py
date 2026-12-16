from auto_ru_photo_parser.body_types import (
    FILTER_GROUPS,
    detect,
    filter_segment,
    group_members,
    refine_with_filter,
)
from auto_ru_photo_parser.extract import filtered_list_url


def test_filter_segments():
    assert filter_segment("sedan") == "body-sedan"
    assert filter_segment("suv") == "body-allroad"
    assert filter_segment("liftback") == "body-liftback"
    assert filter_segment("roadster") is None


def test_filtered_url_keeps_base_and_replaces_old_filter():
    base = "https://auto.ru/cars/all/"
    assert filtered_list_url(base, "body-sedan") == "https://auto.ru/cars/all/body-sedan/"

    region = "https://auto.ru/moskva/cars/all/body-sedan/"
    assert filtered_list_url(region, "body-wagon") == "https://auto.ru/moskva/cars/all/body-wagon/"


def test_refine_inside_filter_group():
    assert refine_with_filter("hatchback", "liftback").slug == "liftback"
    assert refine_with_filter("hatchback", "sedan").slug == "hatchback"
    assert refine_with_filter("cabriolet", "roadster").slug == "roadster"
    assert refine_with_filter("crossover", "suv").slug == "suv"


def test_group_members():
    assert group_members("hatchback") == {"hatchback", "liftback"}
    assert group_members("liftback") == {"hatchback", "liftback"}
    assert group_members("sedan") == {"sedan"}
    assert group_members("crossover") == {"suv", "crossover"}
    assert FILTER_GROUPS["cabriolet"] == {"cabriolet", "roadster"}


def test_detect_unchanged():
    assert detect("Внедорожник 5 дв.").slug == "suv"
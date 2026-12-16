from auto_ru_photo_parser.body_types import all_body_types, detect


def test_russian_and_english_names():
    assert detect("Седан").slug == "sedan"
    assert detect("седан").title == "Седан"
    assert detect("SUV").slug == "suv"
    assert detect("хэтчбек 5 дв.").slug == "hatchback"


def test_specs_line():
    assert detect("Внедорожник 5 дв.").slug == "suv"
    assert detect("Универсал 5 дв.").slug == "wagon"
    assert detect("1.5 л, 115 л.с., бензин").slug == "other"


def test_model_name_is_not_a_body_type():
    assert detect("Kia Seltos I Рестайлинг").slug == "other"
    assert detect("Toyota Camry VI (XV40)").slug == "other"


def test_all_body_types_have_titles():
    for body_type in all_body_types():
        assert body_type.title
        assert body_type.slug == body_type.slug.lower()

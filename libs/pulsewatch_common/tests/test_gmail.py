import pytest
from pulsewatch_common.gmail import NotGmail, normalise_gmail


@pytest.mark.parametrize(
    "raw",
    [
        "p.rathamshah+x@gmail.com",
        "Pratham.Shah@GoogleMail.com",
        "  prathamshah@gmail.com ",
        "p.r.a.t.h.a.m.s.h.a.h+news+more@gmail.com",
    ],
)
def test_variants_map_to_one(raw):
    assert normalise_gmail(raw) == "prathamshah@gmail.com"


@pytest.mark.parametrize(
    "raw",
    [
        "a@yahoo.com",
        "a@gmail.co",
        "a@gmail.com.evil.com",
        "a@@gmail.com",
        "",
        "@gmail.com",
        "+x@gmail.com",
        "....@gmail.com",
        "a b@gmail.com",
        "a@gmail.com\nb@evil.com",
        "a,b@gmail.com",
        "ü@gmail.com",
        "x@sub.gmail.com",
        None,
        5,
    ],
)
def test_refused(raw):
    with pytest.raises(NotGmail):
        normalise_gmail(raw)

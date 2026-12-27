"""Tests for refusing forged form posts (csrf.py)."""

import pytest

from astras_recipe_app import csrf

BASE = "https://recipes.example.com"


@pytest.mark.parametrize("method", ["GET", "HEAD", "OPTIONS", "get"])
def test_requests_that_change_nothing_always_pass(method):
    assert csrf.is_same_origin(method, {"origin": "https://evil.example.net"}, BASE)


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_a_change_from_this_app_passes(method):
    assert csrf.is_same_origin(method, {"origin": "https://recipes.example.com"}, BASE)


@pytest.mark.parametrize(
    "origin",
    [
        "https://evil.example.net",
        "http://recipes.example.com",  # same name, but plain http
        "https://recipes.example.com.evil.example.net",
        "https://recipes.example.com:8443",
        "null",
    ],
)
def test_a_change_from_anywhere_else_is_refused(origin):
    assert not csrf.is_same_origin("POST", {"origin": origin}, BASE)


def test_the_origin_is_compared_without_regard_to_case():
    assert csrf.is_same_origin("POST", {"origin": "HTTPS://Recipes.Example.com"}, BASE)


def test_without_an_origin_the_referer_must_be_this_app():
    page = {"referer": "https://recipes.example.com/protected?x=1"}
    elsewhere = {"referer": "https://evil.example.net/recipes.example.com"}

    assert csrf.is_same_origin("POST", page, BASE)
    assert not csrf.is_same_origin("POST", elsewhere, BASE)


def test_a_change_that_says_nothing_about_where_it_came_from_is_refused():
    assert not csrf.is_same_origin("POST", {}, BASE)
    assert not csrf.is_same_origin("POST", {"origin": "", "referer": ""}, BASE)


def test_localhost_with_a_port_is_its_own_origin():
    local = "http://localhost:8000"

    assert csrf.is_same_origin("POST", {"origin": "http://localhost:8000"}, local)
    assert not csrf.is_same_origin("POST", {"origin": "http://localhost:9000"}, local)

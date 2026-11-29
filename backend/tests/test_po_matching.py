"""Matching a parsed PO's supplier and items to existing contacts and products (no database)."""

from app.models import Contact, ContactRole, Product
from app.po.matching import match_product, match_supplier, normalize_sku


# A supplier contact as it would come back from the database.
def contact(id, name, company=None):
    return Contact(id=id, user_id="user_test", name=name, email=f"c{id}@example.com", company=company, role=ContactRole.factory)


# A product as it would come back from the database.
def product(id, sku, name):
    return Product(id=id, user_id="user_test", sku=sku, name=name)


# ---------- SKU normalization ----------


# Case, spaces and separators do not make two SKUs different.
def test_normalize_sku_ignores_case_spaces_and_separators():
    assert normalize_sku(" do-5qt_red ") == normalize_sku("DO 5QT RED") == "DO5QTRED"


# ---------- Supplier ----------


# A legal suffix on the parsed name still matches the contact's company.
def test_supplier_matches_company_despite_legal_suffix():
    contacts = [contact(1, "Li Wei", "Yantian Cookware")]
    match = match_supplier("Yantian Cookware Co., Ltd.", contacts)
    assert match is not None and match.id == 1


# A small typo still matches.
def test_supplier_matches_with_a_typo():
    contacts = [contact(1, "Li Wei", "Yantian Cookware")]
    assert match_supplier("Yantain Cookware", contacts).id == 1


# The supplier can also be named by the contact person.
def test_supplier_matches_contact_person_name():
    contacts = [contact(1, "Li Wei", "Yantian Cookware")]
    assert match_supplier("li wei", contacts).id == 1


# A shared first word is not enough: "Yantian" alone must not claim "Yantian Cookware".
def test_supplier_does_not_match_on_a_shared_word_only():
    contacts = [contact(1, "Li Wei", "Yantian Cookware")]
    assert match_supplier("Yantian", contacts) is None


# A different company in the same city does not match.
def test_supplier_does_not_match_a_different_company():
    contacts = [contact(1, "Li Wei", "Yantian Cookware")]
    assert match_supplier("Yantian Textiles", contacts) is None


# With several candidates the closest one wins.
def test_supplier_picks_the_best_of_several():
    contacts = [contact(1, "Li Wei", "Yantian Cookware"), contact(2, "Ana Ruiz", "Yantian Cookware Group")]
    assert match_supplier("Yantian Cookware Group", contacts).id == 2


# No name or no contacts means no match.
def test_supplier_none_or_no_contacts_returns_none():
    assert match_supplier(None, [contact(1, "Li Wei", "Yantian Cookware")]) is None
    assert match_supplier("Yantian Cookware", []) is None


# ---------- Product ----------


# SKUs match exactly after normalization.
def test_product_matches_sku_after_normalization():
    products = [product(1, "DO-5QT-RED", "Dutch oven 5qt red")]
    assert match_product("do 5qt red", None, products).id == 1


# Near-identical SKUs are different products: RED must never become BLU.
def test_product_never_fuzzy_matches_a_similar_sku():
    products = [product(1, "DO-5QT-BLU", "Dutch oven 5qt blue")]
    assert match_product("DO-5QT-RED", "Dutch oven 5qt red", products) is None


# A SKU with no match is a new product, even if the name looks familiar.
def test_product_with_unknown_sku_does_not_fall_back_to_name():
    products = [product(1, "DO-5QT-RED", "Dutch oven 5qt red")]
    assert match_product("DO-6QT-RED", "Dutch oven 5qt red", products) is None


# Without a SKU the name is matched loosely.
def test_product_without_sku_matches_by_name():
    products = [product(1, "DO-5QT-RED", "Dutch Oven 5qt Red")]
    assert match_product(None, "dutch oven 5 qt red", products).id == 1


# Without a SKU a different product name does not match.
def test_product_without_sku_does_not_match_a_different_name():
    products = [product(1, "DO-5QT-RED", "Dutch oven 5qt red")]
    assert match_product(None, "Cast iron skillet 12in", products) is None

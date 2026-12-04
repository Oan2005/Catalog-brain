import uuid

import asyncpg
import pytest

from tests.conftest import unique_sku


async def make_product(client, headers, **overrides):
    body = {"sku": unique_sku(), "name_ar": "كوكيز الشوكولاتة", "name_en": "Chocolate cookies",
            "price": "4.500", **overrides}
    resp = await client.post("/v1/products", json=body, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()


async def test_health(client):
    assert (await client.get("/health")).json() == {"status": "ok"}
    assert (await client.get("/health/db")).json() == {"status": "ok"}


async def test_requires_valid_api_key(client):
    assert (await client.get("/v1/products")).status_code == 401
    assert (await client.get("/v1/products", headers={"X-API-Key": "nope"})).status_code == 401


async def test_create_and_get_product(client, tenant_a):
    created = await make_product(client, tenant_a, price="12.250")
    fetched = await client.get(f"/v1/products/{created['id']}", headers=tenant_a)
    assert fetched.status_code == 200
    assert fetched.json()["sku"] == created["sku"]
    assert fetched.json()["price"] == "12.250"


async def test_duplicate_sku_in_same_tenant_is_conflict(client, tenant_a):
    product = await make_product(client, tenant_a)
    resp = await client.post(
        "/v1/products", json={"sku": product["sku"], "name_en": "x", "price": "1"}, headers=tenant_a
    )
    assert resp.status_code == 409


async def test_same_sku_allowed_across_tenants(client, tenant_a, tenant_b):
    sku = unique_sku()
    await make_product(client, tenant_a, sku=sku)
    await make_product(client, tenant_b, sku=sku)


async def test_tenant_cannot_see_other_tenants_product(client, tenant_a, tenant_b):
    product = await make_product(client, tenant_a)
    assert (await client.get(f"/v1/products/{product['id']}", headers=tenant_b)).status_code == 404
    listed = (await client.get("/v1/products?limit=100", headers=tenant_b)).json()
    assert product["id"] not in {p["id"] for p in listed}


async def test_cannot_attach_product_to_other_tenants_category(client, tenant_a, tenant_b):
    cat = await client.post(
        "/v1/categories", json={"slug": f"c-{unique_sku()}", "name_en": "Cookies"}, headers=tenant_a
    )
    assert cat.status_code == 201
    resp = await client.post(
        "/v1/products",
        json={"sku": unique_sku(), "name_en": "x", "price": "1", "category_id": cat.json()["id"]},
        headers=tenant_b,
    )
    assert resp.status_code == 409  # composite foreign key (tenant_id, category_id) rejects it


async def test_rls_hides_rows_from_unscoped_connection(client, tenant_a, db_urls):
    """The guarantee lives in the database, not in the API code."""
    await make_product(client, tenant_a)
    conn = await asyncpg.connect(db_urls[1].replace("+asyncpg", ""))  # app_user, no tenant set
    try:
        assert await conn.fetchval("SELECT count(*) FROM products") == 0
    finally:
        await conn.close()


async def test_search_finds_arabic_and_english_and_respects_tenancy(client, tenant_a, tenant_b):
    product = await make_product(client, tenant_a, name_ar="معمول بالتمر", name_en="Date maamoul")
    ar = await client.get("/v1/search", params={"q": "معمول"}, headers=tenant_a)
    en = await client.get("/v1/search", params={"q": "maamoul"}, headers=tenant_a)
    other = await client.get("/v1/search", params={"q": "maamoul"}, headers=tenant_b)
    assert product["id"] in {h["id"] for h in ar.json()}
    assert product["id"] in {h["id"] for h in en.json()}
    assert product["id"] not in {h["id"] for h in other.json()}


# ---- PATCH / DELETE ------------------------------------------------------------------------

def _without_updated_fields(product: dict, *fields: str) -> dict:
    return {k: v for k, v in product.items() if k not in fields}


async def test_patch_price_changes_only_price(client, tenant_a):
    product = await make_product(client, tenant_a, price="4.500", description_en="Crunchy")
    resp = await client.patch(f"/v1/products/{product['id']}", json={"price": "5.750"}, headers=tenant_a)
    assert resp.status_code == 200, resp.text
    assert resp.json()["price"] == "5.750"

    fetched = (await client.get(f"/v1/products/{product['id']}", headers=tenant_a)).json()
    assert fetched["price"] == "5.750"
    assert _without_updated_fields(fetched, "price") == _without_updated_fields(product, "price")


async def test_patch_unknown_product_is_404(client, tenant_a):
    resp = await client.patch(
        "/v1/products/00000000-0000-0000-0000-000000000000", json={"price": "1"}, headers=tenant_a
    )
    assert resp.status_code == 404


async def test_tenant_cannot_patch_other_tenants_product(client, tenant_a, tenant_b):
    product = await make_product(client, tenant_a, price="4.500")
    resp = await client.patch(f"/v1/products/{product['id']}", json={"price": "0.001"}, headers=tenant_b)
    assert resp.status_code == 404
    fetched = (await client.get(f"/v1/products/{product['id']}", headers=tenant_a)).json()
    assert fetched == product


async def test_patch_sku_to_existing_sku_in_same_tenant_is_conflict(client, tenant_a):
    first = await make_product(client, tenant_a)
    second = await make_product(client, tenant_a)
    resp = await client.patch(f"/v1/products/{second['id']}", json={"sku": first["sku"]}, headers=tenant_a)
    assert resp.status_code == 409


async def test_patch_that_removes_every_name_is_422(client, tenant_a):
    both = await make_product(client, tenant_a, name_ar="كعك", name_en="Kaak")
    resp = await client.patch(
        f"/v1/products/{both['id']}", json={"name_ar": None, "name_en": None}, headers=tenant_a
    )
    assert resp.status_code == 422

    # Only one name stored; nulling it must fail too, even though the body sends just one field.
    english_only = await make_product(client, tenant_a, name_ar=None, name_en="Kaak")
    resp = await client.patch(f"/v1/products/{english_only['id']}", json={"name_en": None}, headers=tenant_a)
    assert resp.status_code == 422
    fetched = (await client.get(f"/v1/products/{english_only['id']}", headers=tenant_a)).json()
    assert fetched["name_en"] == "Kaak"


@pytest.mark.parametrize("field", ["price", "sku", "currency", "attributes", "is_active"])
async def test_patch_null_for_required_column_is_422(client, tenant_a, field):
    product = await make_product(client, tenant_a)
    resp = await client.patch(f"/v1/products/{product['id']}", json={field: None}, headers=tenant_a)
    assert resp.status_code == 422, resp.text
    fetched = (await client.get(f"/v1/products/{product['id']}", headers=tenant_a)).json()
    assert fetched == product


async def _set_active(client, headers, product_id, active):
    resp = await client.patch(f"/v1/products/{product_id}", json={"is_active": active}, headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


async def _search_ids(client, headers, q):
    resp = await client.get("/v1/search", params={"q": q}, headers=headers)
    assert resp.status_code == 200, resp.text
    return {h["id"] for h in resp.json()}


async def _searchable_product(client, headers):
    token = f"hideme{uuid.uuid4().hex[:8]}"  # a word no other product has
    product = await make_product(client, headers, name_en=f"Ka'ak {token}")
    assert product["id"] in await _search_ids(client, headers, token)
    return product, token


async def test_patch_is_active_false_hides_product(client, tenant_a):
    product = await make_product(client, tenant_a)
    assert (await _set_active(client, tenant_a, product["id"], False))["is_active"] is False
    fetched = (await client.get(f"/v1/products/{product['id']}", headers=tenant_a)).json()
    assert fetched["is_active"] is False


async def test_hidden_product_is_not_in_search(client, tenant_a):
    product, token = await _searchable_product(client, tenant_a)
    await _set_active(client, tenant_a, product["id"], False)
    assert product["id"] not in await _search_ids(client, tenant_a, token)


async def test_hidden_product_is_still_in_merchant_list_and_get(client, tenant_a):
    product = await make_product(client, tenant_a)
    await _set_active(client, tenant_a, product["id"], False)

    fetched = await client.get(f"/v1/products/{product['id']}", headers=tenant_a)
    assert fetched.status_code == 200
    assert fetched.json()["is_active"] is False
    listed = {p["id"]: p for p in (await client.get("/v1/products?limit=100", headers=tenant_a)).json()}
    assert listed[product["id"]]["is_active"] is False


async def test_patch_is_active_true_returns_product_to_search(client, tenant_a):
    product, token = await _searchable_product(client, tenant_a)
    await _set_active(client, tenant_a, product["id"], False)
    assert product["id"] not in await _search_ids(client, tenant_a, token)

    assert (await _set_active(client, tenant_a, product["id"], True))["is_active"] is True
    assert product["id"] in await _search_ids(client, tenant_a, token)


async def test_delete_product_then_get_is_404(client, tenant_a):
    product = await make_product(client, tenant_a)
    resp = await client.delete(f"/v1/products/{product['id']}", headers=tenant_a)
    assert resp.status_code == 204
    assert resp.content == b""
    assert (await client.get(f"/v1/products/{product['id']}", headers=tenant_a)).status_code == 404


async def test_tenant_cannot_delete_other_tenants_product(client, tenant_a, tenant_b):
    product = await make_product(client, tenant_a)
    resp = await client.delete(f"/v1/products/{product['id']}", headers=tenant_b)
    assert resp.status_code == 404
    assert (await client.get(f"/v1/products/{product['id']}", headers=tenant_a)).status_code == 200


async def test_delete_product_referenced_by_order_is_conflict(client, tenant_a, db_urls):
    """order_items -> products has no ON DELETE clause, so an ordered product cannot be deleted.

    There is no orders API yet, so the order is inserted directly as the owner (bypasses RLS).
    """
    product = await make_product(client, tenant_a, price="4.500")
    conn = await asyncpg.connect(db_urls[0].replace("+asyncpg", ""))
    try:
        tenant_id = await conn.fetchval("SELECT tenant_id FROM products WHERE id = $1", product["id"])
        order_id = await conn.fetchval(
            "INSERT INTO orders (tenant_id, customer_name, customer_phone, total)"
            " VALUES ($1, 'Test', '+962700000000', 4.5) RETURNING id",
            tenant_id,
        )
        await conn.execute(
            "INSERT INTO order_items (tenant_id, order_id, product_id, quantity, unit_price)"
            " VALUES ($1, $2, $3, 1, 4.5)",
            tenant_id, order_id, product["id"],
        )
    finally:
        await conn.close()

    resp = await client.delete(f"/v1/products/{product['id']}", headers=tenant_a)
    assert resp.status_code == 409
    assert "order" in resp.json()["detail"].lower()
    assert (await client.get(f"/v1/products/{product['id']}", headers=tenant_a)).status_code == 200

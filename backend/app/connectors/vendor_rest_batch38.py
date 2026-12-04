"""Native REST connectors for catalog conversion batch 38.

Converts the last seventeen OpenAPI-generated connector keys to hand-written
:class:`VendorSpec` definitions with fixed hosts and explicit auth. The
generated modules stay on disk; native builtins are registered first and
win the same-key/same-version registration (generated registration becomes
an idempotent no-op).

Only the high-value operations are exposed natively. Every operation key,
method, and path below exists verbatim in the generated connector table;
the rest of the generated surface is intentionally deferred.
"""

from __future__ import annotations

from typing import Any

from app.connectors import (
    ConnectorDefinitionV1,
    ConnectorLifecycle,
    ConnectorOperationV1,
    CredentialTypeV1,
)
from app.connectors.vendor_rest import VendorOperation, VendorRESTConnector, VendorSpec


BATCH38_CATALOG_KEYS = frozenset({
    "coin_gecko",
    "dummy_json",
    "frankfurter",
    "httpbin",
    "json_placeholder",
    "open_meteo",
    "open_meteo_air",
    "open_meteo_climate",
    "open_meteo_elevation",
    "open_meteo_ensemble",
    "open_meteo_flood",
    "open_meteo_historical_weather",
    "open_meteo_marine",
    "open_meteo_seasonal",
    "open_notify",
    "open_router",
    "poke_api",
})
BATCH38_KEYS = BATCH38_CATALOG_KEYS
BATCH38_IMPLEMENTED_KEYS = BATCH38_CATALOG_KEYS

# Generated operations intentionally not exposed by the native surface.
# Kept explicit so the conversion report can distinguish "covered" from
# "out of scope" without re-reading the generated tables.
DEFERRED_OPERATIONS: dict[str, tuple[str, ...]] = {
    "coin_gecko": (
        "simple_supported_currencies",
        "simple_token_price",
        "coins_list",
        "coins_id_tickers",
        "coins_id_history",
        "coins_id_market_chart",
        "coins_id_market_chart_range",
        "coins_id_ohlc",
        "coins_contract_address",
        "contract_address_market_chart",
        "contract_address_market_chart_range",
        "asset_platforms_list",
        "token_lists",
        "coins_categories_list",
        "coins_categories",
        "rwas_list",
        "rwas_markets",
        "rwas_id",
        "rwas_issuers_list",
        "rwas_issuers_id",
        "exchanges",
        "exchanges_list",
        "exchanges_id",
        "exchanges_id_tickers",
        "exchanges_id_volume_chart",
        "derivatives_tickers",
        "derivatives_exchanges",
        "derivatives_exchanges_id",
        "derivatives_exchanges_list",
        "entities_list",
        "companies_public_treasury",
        "public_treasury_entity",
        "public_treasury_entity_chart",
        "public_treasury_transaction_history",
        "nfts_list",
        "nfts_id",
        "nfts_contract_address",
        "exchange_rates",
        "crypto_global",
        "global_defi",
        "pool_address",
        "trending_pools_list",
        "trending_pools_network",
        "top_pools_network",
    ),
    "dummy_json": (
        "getcart",
        "listcarts",
        "listquotes",
        "listtodos",
    ),
    "httpbin": (
        "get_absolute_redirect_n",
        "get_anything",
        "delete_anything",
        "patch_anything",
        "put_anything",
        "delete_anything_anything",
        "patch_anything_anything",
        "post_anything_anything",
        "put_anything_anything",
        "get_base64_value",
        "get_basic_auth_user_passwd",
        "get_bearer",
        "get_brotli",
        "get_bytes_n",
        "get_cache",
        "get_cache_value",
        "get_cookies",
        "get_cookies_delete",
        "get_cookies_set",
        "get_cookies_set_name_value",
        "get_deflate",
        "delete_delay_delay",
        "get_delay_delay",
        "patch_delay_delay",
        "post_delay_delay",
        "put_delay_delay",
        "delete_delete",
        "get_deny",
        "get_digest_auth_qop_user_passwd",
        "get_digest_auth_qop_user_passwd_algorithm",
        "get_digest_auth_qop_user_passwd_algorithm_stale_after",
        "get_drip",
        "get_encoding_utf8",
        "get_etag_etag",
        "get_gzip",
        "get_hidden_basic_auth_user_passwd",
        "get_html",
        "get_image",
        "get_image_jpeg",
        "get_image_png",
        "get_image_svg",
        "get_image_webp",
        "get_links_n_offset",
        "patch_patch",
    ),
    "json_placeholder": (
        "deletepost",
        "listcomments",
        "listtodos",
    ),
    "poke_api": (
        "pokemon_color_list",
        "pokemon_color_retrieve",
        "pokemon_form_retrieve",
        "pokemon_habitat_list",
        "pokemon_habitat_retrieve",
        "pokemon_shape_list",
        "pokemon_shape_retrieve",
    ),
}


VENDOR_SPECS: dict[str, VendorSpec] = {
    "coin_gecko": VendorSpec(
        key="coin_gecko",
        display_name="CoinGecko",
        description="CoinGecko demo-API market prices, coin metadata, and search.",
        category="finance",
        base_url="https://api.coingecko.com/api/v3",
        auth_kind="header",
        auth_header="x-cg-demo-api-key",
        credential_fields=("api_key",),
        operations={
            "ping_server": VendorOperation(
                "ping_server", "Ping Server", "GET", "/ping",
                description="Check that the CoinGecko API is reachable.",
            ),
            "simple_price": VendorOperation(
                "simple_price", "Simple Price", "GET", "/simple/price",
                ("vs_currencies",),
                description=(
                    "Get current prices; pass vs_currencies plus ids, symbols, "
                    "or names as query params."
                ),
            ),
            "coins_markets": VendorOperation(
                "coins_markets", "Coins Markets", "GET", "/coins/markets",
                ("vs_currency",),
                description=(
                    "List coins with market data; pass vs_currency plus ids, "
                    "category, order, per_page, and page as query params."
                ),
            ),
            "coins_id": VendorOperation(
                "coins_id", "Coin Detail", "GET", "/coins/{id}",
                ("id",),
                description=(
                    "Get a coin by id; pass localization, tickers, market_data, "
                    "and sparkline as query params."
                ),
            ),
            "search_data": VendorOperation(
                "search_data", "Search", "GET", "/search",
                ("query",),
                description="Search coins, exchanges, and categories by query.",
            ),
            "trending_search": VendorOperation(
                "trending_search", "Trending Search", "GET", "/search/trending",
                description="List the trending coins, NFTs, and categories.",
            ),
        },
    ),
    "dummy_json": VendorSpec(
        key="dummy_json",
        display_name="DummyJSON",
        description="DummyJSON sample products, users, and posts.",
        category="developer",
        base_url="https://dummyjson.com",
        auth_kind="none",
        credential_fields=(),
        operations={
            "listproducts": VendorOperation(
                "listproducts", "List Products", "GET", "/products",
                description="List sample products; pass limit and skip as query params.",
            ),
            "getproduct": VendorOperation(
                "getproduct", "Get Product", "GET", "/products/{id}", ("id",),
            ),
            "searchproducts": VendorOperation(
                "searchproducts", "Search Products", "GET", "/products/search",
                ("q",),
                description="Search sample products by the q query parameter.",
            ),
            "listusers": VendorOperation(
                "listusers", "List Users", "GET", "/users",
                description="List sample users; pass limit as a query parameter.",
            ),
            "getuser": VendorOperation(
                "getuser", "Get User", "GET", "/users/{id}", ("id",),
            ),
            "listposts": VendorOperation(
                "listposts", "List Posts", "GET", "/posts",
                description="List sample posts; pass limit as a query parameter.",
            ),
        },
    ),
    "frankfurter": VendorSpec(
        key="frankfurter",
        display_name="Frankfurter FX",
        description="Frankfurter exchange rates and supported currencies.",
        category="finance",
        base_url="https://api.frankfurter.dev/v1",
        auth_kind="none",
        credential_fields=(),
        operations={
            "get_currencies": VendorOperation(
                "get_currencies", "Get Currencies", "GET", "/currencies",
                description="List supported currency codes and names.",
            ),
            "get_latest": VendorOperation(
                "get_latest", "Get Latest Rates", "GET", "/latest",
                description="Get the latest exchange rates; pass base and symbols as query params.",
            ),
            "get_date": VendorOperation(
                "get_date", "Get Rates For Date", "GET", "/{date}", ("date",),
                description="Get historical rates for a date (YYYY-MM-DD).",
            ),
            "get_start_date": VendorOperation(
                "get_start_date", "Get Rates From Date", "GET", "/{start_date}..",
                ("start_date",),
                description=(
                    "Get the rate range from start_date to the latest date; "
                    "pass base and symbols as query params."
                ),
            ),
            "get_start_date_end_date": VendorOperation(
                "get_start_date_end_date", "Get Rates Range", "GET",
                "/{start_date}..{end_date}", ("start_date", "end_date"),
                description=(
                    "Get rates between two dates; pass base and symbols as "
                    "query params."
                ),
            ),
        },
    ),
    "httpbin": VendorSpec(
        key="httpbin",
        display_name="httpbin",
        description="httpbin HTTP request inspection and echo endpoints.",
        category="developer",
        base_url="https://httpbin.org",
        auth_kind="none",
        credential_fields=(),
        operations={
            "get_get": VendorOperation(
                "get_get", "GET Request", "GET", "/get",
                description="Return the request query string and headers.",
            ),
            "get_headers": VendorOperation(
                "get_headers", "Headers", "GET", "/headers",
                description="Return the request headers.",
            ),
            "get_ip": VendorOperation(
                "get_ip", "IP", "GET", "/ip",
                description="Return the caller IP address.",
            ),
            "get_json": VendorOperation(
                "get_json", "JSON", "GET", "/json",
                description="Return a sample JSON payload.",
            ),
            "post_anything": VendorOperation(
                "post_anything", "POST Anything", "POST", "/anything",
                description="Echo a POST body, query string, and headers.",
            ),
            "get_anything_anything": VendorOperation(
                "get_anything_anything", "GET Anything Path", "GET",
                "/anything/{anything}", ("anything",),
                description="Echo the request under an arbitrary path segment.",
            ),
        },
    ),
    "json_placeholder": VendorSpec(
        key="json_placeholder",
        display_name="JSONPlaceholder",
        description="JSONPlaceholder sample posts, users, and todos.",
        category="developer",
        base_url="https://jsonplaceholder.typicode.com",
        auth_kind="none",
        credential_fields=(),
        operations={
            "listposts": VendorOperation(
                "listposts", "List Posts", "GET", "/posts",
                description="List sample posts; pass userId as a query parameter.",
            ),
            "getpost": VendorOperation(
                "getpost", "Get Post", "GET", "/posts/{id}", ("id",),
            ),
            "createpost": VendorOperation(
                "createpost", "Create Post", "POST", "/posts",
                retryable=False, idempotency="non_idempotent",
                description="Create a sample post from the request body.",
            ),
            "updatepost": VendorOperation(
                "updatepost", "Update Post", "PUT", "/posts/{id}", ("id",),
                description="Replace a sample post with the request body.",
            ),
            "listusers": VendorOperation(
                "listusers", "List Users", "GET", "/users",
                description="List sample users.",
            ),
            "getuser": VendorOperation(
                "getuser", "Get User", "GET", "/users/{id}", ("id",),
            ),
        },
    ),
    "open_meteo": VendorSpec(
        key="open_meteo",
        display_name="Open-Meteo",
        description="Open-Meteo weather forecasts for a coordinate.",
        category="developer",
        base_url="https://api.open-meteo.com",
        auth_kind="none",
        credential_fields=(),
        operations={
            "get_v1_forecast": VendorOperation(
                "get_v1_forecast", "Get Forecast", "GET", "/v1/forecast",
                ("latitude", "longitude"),
                description=(
                    "Get a weather forecast; pass latitude and longitude plus "
                    "hourly, daily, current, and unit query params."
                ),
            ),
        },
    ),
    "open_meteo_air": VendorSpec(
        key="open_meteo_air",
        display_name="Open-Meteo Air Quality",
        description="Open-Meteo air quality forecasts for a coordinate.",
        category="developer",
        base_url="https://air-quality-api.open-meteo.com",
        auth_kind="none",
        credential_fields=(),
        operations={
            "get_v1_air_quality": VendorOperation(
                "get_v1_air_quality", "Get Air Quality", "GET", "/v1/air-quality",
                ("latitude", "longitude"),
                description=(
                    "Get an air quality forecast; pass latitude and longitude "
                    "plus hourly, current, timezone, and forecast query params."
                ),
            ),
        },
    ),
    "open_meteo_climate": VendorSpec(
        key="open_meteo_climate",
        display_name="Open-Meteo Climate",
        description="Open-Meteo climate-change projections for a coordinate.",
        category="developer",
        base_url="https://climate-api.open-meteo.com",
        auth_kind="none",
        credential_fields=(),
        operations={
            "get_v1_climate": VendorOperation(
                "get_v1_climate", "Get Climate Projection", "GET", "/v1/climate",
                ("latitude", "longitude", "start_date", "end_date"),
                description=(
                    "Get climate projections; pass latitude, longitude, "
                    "start_date, end_date, and daily variables."
                ),
            ),
        },
    ),
    "open_meteo_elevation": VendorSpec(
        key="open_meteo_elevation",
        display_name="Open-Meteo Elevation",
        description="Open-Meteo elevation lookup for coordinates.",
        category="developer",
        base_url="https://api.open-meteo.com",
        auth_kind="none",
        credential_fields=(),
        operations={
            "get_v1_elevation": VendorOperation(
                "get_v1_elevation", "Get Elevation", "GET", "/v1/elevation",
                ("latitude", "longitude"),
                description="Look up elevation for latitude and longitude.",
            ),
        },
    ),
    "open_meteo_ensemble": VendorSpec(
        key="open_meteo_ensemble",
        display_name="Open-Meteo Ensemble",
        description="Open-Meteo ensemble weather forecasts for a coordinate.",
        category="developer",
        base_url="https://ensemble-api.open-meteo.com",
        auth_kind="none",
        credential_fields=(),
        operations={
            "get_v1_ensemble": VendorOperation(
                "get_v1_ensemble", "Get Ensemble Forecast", "GET", "/v1/ensemble",
                ("latitude", "longitude"),
                description=(
                    "Get an ensemble forecast; pass latitude and longitude plus "
                    "hourly, daily, models, and unit query params."
                ),
            ),
        },
    ),
    "open_meteo_flood": VendorSpec(
        key="open_meteo_flood",
        display_name="Open-Meteo Flood",
        description="Open-Meteo river flood forecasts for a coordinate.",
        category="developer",
        base_url="https://flood-api.open-meteo.com",
        auth_kind="none",
        credential_fields=(),
        operations={
            "get_v1_flood": VendorOperation(
                "get_v1_flood", "Get Flood Forecast", "GET", "/v1/flood",
                ("latitude", "longitude"),
                description=(
                    "Get a flood forecast; pass latitude and longitude plus "
                    "daily, timezone, and forecast query params."
                ),
            ),
        },
    ),
    "open_meteo_historical_weather": VendorSpec(
        key="open_meteo_historical_weather",
        display_name="Open-Meteo Historical Weather",
        description="Open-Meteo historical weather archive for a coordinate.",
        category="developer",
        base_url="https://archive-api.open-meteo.com",
        auth_kind="none",
        credential_fields=(),
        operations={
            "get_v1_archive": VendorOperation(
                "get_v1_archive", "Get Historical Weather", "GET", "/v1/archive",
                ("latitude", "longitude", "start_date", "end_date"),
                description=(
                    "Get archived weather; pass latitude, longitude, "
                    "start_date, end_date, and hourly/daily variables."
                ),
            ),
        },
    ),
    "open_meteo_marine": VendorSpec(
        key="open_meteo_marine",
        display_name="Open-Meteo Marine",
        description="Open-Meteo marine weather forecasts for a coordinate.",
        category="developer",
        base_url="https://marine-api.open-meteo.com",
        auth_kind="none",
        credential_fields=(),
        operations={
            "get_v1_marine": VendorOperation(
                "get_v1_marine", "Get Marine Forecast", "GET", "/v1/marine",
                ("latitude", "longitude"),
                description=(
                    "Get a marine forecast; pass latitude and longitude plus "
                    "hourly, daily, current, and unit query params."
                ),
            ),
        },
    ),
    "open_meteo_seasonal": VendorSpec(
        key="open_meteo_seasonal",
        display_name="Open-Meteo Seasonal",
        description="Open-Meteo seasonal weather forecasts for a coordinate.",
        category="developer",
        base_url="https://seasonal-api.open-meteo.com",
        auth_kind="none",
        credential_fields=(),
        operations={
            "get_v1_seasonal": VendorOperation(
                "get_v1_seasonal", "Get Seasonal Forecast", "GET", "/v1/seasonal",
                ("latitude", "longitude"),
                description=(
                    "Get a seasonal forecast; pass latitude and longitude plus "
                    "hourly, daily, weekly, monthly, and unit query params."
                ),
            ),
        },
    ),
    "open_notify": VendorSpec(
        key="open_notify",
        display_name="Open Notify",
        description="Open Notify ISS position and astronauts in space.",
        category="developer",
        base_url="http://api.open-notify.org",
        auth_kind="none",
        credential_fields=(),
        operations={
            "astros": VendorOperation(
                "astros", "Astronauts", "GET", "/astros.json",
                description="List people currently in space.",
            ),
            "issnow": VendorOperation(
                "issnow", "ISS Position", "GET", "/iss-now.json",
                description="Get the current International Space Station position.",
            ),
        },
    ),
    "open_router": VendorSpec(
        key="open_router",
        display_name="OpenRouter",
        description="OpenRouter model listing, key info, and chat completions.",
        category="ai",
        base_url="https://openrouter.ai/api/v1",
        auth_kind="bearer",
        credential_fields=("access_token",),
        operations={
            "listmodels": VendorOperation(
                "listmodels", "List Models", "GET", "/models",
                description="List models available through OpenRouter.",
            ),
            "keyinfo": VendorOperation(
                "keyinfo", "Key Info", "GET", "/auth/key",
                description="Get rate-limit and usage information for the API key.",
            ),
            "chatcompletion": VendorOperation(
                "chatcompletion", "Chat Completion", "POST", "/chat/completions",
                retryable=False, idempotency="non_idempotent",
                description="Create a chat completion from an OpenAI-compatible body.",
            ),
        },
    ),
    "poke_api": VendorSpec(
        key="poke_api",
        display_name="PokéAPI",
        description="PokéAPI Pokémon, species, form, and encounter data.",
        category="developer",
        base_url="https://pokeapi.co",
        auth_kind="none",
        credential_fields=(),
        operations={
            "pokemon_list": VendorOperation(
                "pokemon_list", "List Pokemon", "GET", "/api/v2/pokemon/",
                description="List Pokemon; pass limit and offset as query params.",
            ),
            "pokemon_retrieve": VendorOperation(
                "pokemon_retrieve", "Get Pokemon", "GET", "/api/v2/pokemon/{id}/",
                ("id",),
            ),
            "pokemon_encounters_list": VendorOperation(
                "pokemon_encounters_list", "List Pokemon Encounters", "GET",
                "/api/v2/pokemon/{pokemon_id}/encounters", ("pokemon_id",),
            ),
            "pokemon_species_list": VendorOperation(
                "pokemon_species_list", "List Pokemon Species", "GET",
                "/api/v2/pokemon-species/",
                description="List Pokemon species; pass limit and offset as query params.",
            ),
            "pokemon_species_retrieve": VendorOperation(
                "pokemon_species_retrieve", "Get Pokemon Species", "GET",
                "/api/v2/pokemon-species/{id}/", ("id",),
            ),
            "pokemon_form_list": VendorOperation(
                "pokemon_form_list", "List Pokemon Forms", "GET",
                "/api/v2/pokemon-form/",
                description="List Pokemon forms; pass limit and offset as query params.",
            ),
        },
    ),
}


def _build_definition(spec: VendorSpec) -> ConnectorDefinitionV1:
    credential_require = spec.key if spec.credential_fields else None
    operations = {
        key: ConnectorOperationV1(
            connector_key=spec.key,
            connector_version="1.0.0",
            operation_key=key,
            operation_version="1.0.0",
            display_name=op.display_name,
            description=op.description or f"{op.display_name} for {spec.display_name}.",
            input_schema={
                "type": "object",
                "properties": {"params": {"type": "object"}, "body": {"type": "object"}},
                "required": list(dict.fromkeys((*getattr(spec, "extra_required", ()), *op.requires))),
            },
            output_schema={"type": "object"},
            credential_require=credential_require,
            retryable=op.retryable,
            idempotency=op.idempotency,
            node_types=[spec.key],
        )
        for key, op in spec.operations.items()
    }
    credential_types: dict[str, Any] = {}
    if spec.credential_fields:
        credential_properties = {
            field: {"type": "string", "title": field.replace("_", " ").title()}
            for field in spec.credential_fields
        }
        credential_types = {
            spec.key: CredentialTypeV1(
                type_key=spec.key,
                display_name=f"{spec.display_name} Credentials",
                description=f"Credentials for {spec.display_name}.",
                secret_fields=list(spec.credential_fields),
                validation_schema={"type": "object", "properties": credential_properties},
                encryption_required=True,
            )
        }
    return ConnectorDefinitionV1(
        connector_key=spec.key,
        display_name=spec.display_name,
        description=spec.description,
        category=spec.category,
        connector_version="1.0.0",
        lifecycle_status=ConnectorLifecycle.BETA.value,
        operations=operations,
        triggers={},
        credential_types=credential_types,
        metadata={
            "implementation": "native",
            "batch": "catalog_conversion_38",
            "converted_from": "openapi-import",
        },
    )


def build_batch38_connectors() -> list[tuple[VendorRESTConnector, ConnectorDefinitionV1]]:
    return [(VendorRESTConnector(spec), _build_definition(spec)) for spec in VENDOR_SPECS.values()]

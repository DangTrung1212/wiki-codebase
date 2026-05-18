"""Test symbol extraction."""

import pytest
from pathlib import Path
from coco_wiki.symbols.extractor import SymbolExtractor, Symbol

def test_extract_typescript_symbols(ts_fixtures: Path):
    """Test extracting symbols from TypeScript."""
    extractor = SymbolExtractor()
    sample_ts = ts_fixtures / "sample.ts"

    symbols = extractor.extract(sample_ts, sample_ts.read_text())

    # Should find: User interface, UserService class, 2 methods, validateEmail function, UserId type
    assert len(symbols) >= 5

    # Check interface
    user_interface = next(s for s in symbols if s.name == "User" and s.kind == "interface")
    assert user_interface is not None
    assert user_interface.is_exported is True

    # Check class
    service_class = next(s for s in symbols if s.name == "UserService" and s.kind == "class")
    assert service_class is not None
    assert service_class.is_exported is True

    # Check methods
    get_user = next(s for s in symbols if s.name == "getUser" and s.kind == "method")
    assert get_user is not None
    assert get_user.qualified_name == "UserService.getUser"

    # Check function
    validate_fn = next(s for s in symbols if s.name == "validateEmail" and s.kind == "function")
    assert validate_fn is not None
    assert validate_fn.is_exported is True

def test_extract_javascript_symbols(js_fixtures: Path):
    """Test extracting symbols from JavaScript."""
    extractor = SymbolExtractor()
    sample_js = js_fixtures / "sample.js"

    symbols = extractor.extract(sample_js, sample_js.read_text())

    # Should find: OrderService class, 1 method, calculateTotal function, applyDiscount arrow function
    assert len(symbols) >= 4

    # Check class
    order_service = next(s for s in symbols if s.name == "OrderService" and s.kind == "class")
    assert order_service is not None

    # Check method
    create_order = next(s for s in symbols if s.name == "createOrder" and s.kind == "method")
    assert create_order is not None
    assert create_order.qualified_name == "OrderService.createOrder"

    # Check function
    calc_total = next(s for s in symbols if s.name == "calculateTotal" and s.kind == "function")
    assert calc_total is not None

    # Check arrow function
    apply_discount = next(s for s in symbols if s.name == "applyDiscount")
    assert apply_discount is not None

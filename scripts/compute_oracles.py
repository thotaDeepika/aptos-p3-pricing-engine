"""Compute brute-force oracle values for all 40 golden carts."""
import sys, json
sys.path.insert(0, '.')
from app.engine.optimizer import optimize
from app.engine.candidates import generate_candidates
from app.engine.index import RuleIndex
from app.engine.pricer import price_cart
from app.domain.cart import Cart, CartLine
from app.domain.rules import parse_rule
from app.engine.compiler import compile_rule


def mk_cart(lines, visit_count=1, cid="C1"):
    return Cart(
        customer_id=cid, currency="USD", visit_count=visit_count,
        lines=tuple(
            CartLine(line_id=f"L{i+1}", product_id=p, category_id=cat,
                     quantity=q, unit_price_minor=u)
            for i, (p, cat, q, u) in enumerate(lines)
        ),
    )


def mk_rules(*rd):
    return [
        compile_rule(parse_rule({"rule_id": f"R{i:03}", "priority": 0, **d}))
        for i, d in enumerate(rd)
    ]


def oracle(cart, rules):
    units = cart.expand_units()
    cands = generate_candidates(cart, units, RuleIndex(rules))
    greedy = optimize(cands, cart, mode="greedy")
    bf = optimize(cands, cart, mode="brute_force")
    q = price_cart(cart, units, bf)
    return {
        "greedy_saving": greedy.total_saving_minor,
        "oracle_saving": bf.total_saving_minor,
        "greedy_wrong": greedy.total_saving_minor < bf.total_saving_minor,
        "total_minor": cart.subtotal_minor - bf.total_saving_minor,
        "total_discount_minor": bf.total_saving_minor,
        "subtotal_minor": cart.subtotal_minor,
        "line_discounts": [la.discount_minor for la in q.lines],
        "line_finals": [la.final_minor for la in q.lines],
        "promotions": [
            {"rule_id": p.rule_id, "rule_type": p.rule_type,
             "saving_minor": p.saving_minor}
            for p in q.promotions
        ],
    }


CASES = []


def add(id_, desc, lines_def, rules_def, visit_count=1):
    cart = mk_cart(lines_def, visit_count=visit_count)
    rules = mk_rules(*rules_def)
    r = oracle(cart, rules)
    CASES.append({
        "id": id_, "description": desc,
        "greedy_wrong": r["greedy_wrong"],
        "greedy_saving": r["greedy_saving"],
        "oracle_saving": r["oracle_saving"],
        "total_minor": r["total_minor"],
        "total_discount_minor": r["total_discount_minor"],
        "subtotal_minor": r["subtotal_minor"],
        "line_discounts": r["line_discounts"],
        "line_finals": r["line_finals"],
        "promotions": r["promotions"],
        "visit_count": visit_count,
        "lines": [
            {"product_id": p, "category_id": cat, "quantity": q, "unit_price_minor": u}
            for p, cat, q, u in lines_def
        ],
        "rules": rules_def,
    })
    gw = "GREEDY-WRONG" if r["greedy_wrong"] else "ok"
    print(f"{id_}: oracle={r['oracle_saving']} greedy={r['greedy_saving']} [{gw}]")


# ── 8 greedy-wrong ──────────────────────────────────────────────────────────
add("GW-01", "Aptos spec BXGY p10 saves 1000 vs PERCENT_OFF p5 saves 1600",
    [("SHIRT", "APP", 2, 2000), ("CAP", "ACC", 1, 1000)],
    [
        {"type": "BUY_X_GET_Y", "priority": 10,
         "buy_product_ids": ["SHIRT"], "buy_quantity": 2,
         "get_product_ids": ["CAP"], "get_quantity": 1},
        {"type": "PERCENT_OFF", "priority": 5,
         "product_ids": ["SHIRT"], "percent": 40},
    ])

add("GW-02", "Priority 10/20pct loses to priority 5/50pct on same item",
    [("SHIRT", "APP", 1, 1000)],
    [
        {"type": "PERCENT_OFF", "priority": 10, "product_ids": ["SHIRT"], "percent": 20},
        {"type": "PERCENT_OFF", "priority": 5, "product_ids": ["SHIRT"], "percent": 50},
    ])

add("GW-03", "BXGY buy2get1 saves 2000 vs PERCENT_OFF 60pct saves 3600",
    [("SHIRT", "APP", 3, 2000)],
    [
        {"type": "BUY_X_GET_Y", "priority": 8,
         "buy_product_ids": ["SHIRT"], "buy_quantity": 2,
         "get_product_ids": ["SHIRT"], "get_quantity": 1},
        {"type": "PERCENT_OFF", "priority": 5, "product_ids": ["SHIRT"], "percent": 60},
    ])

add("GW-04", "BXGY free cushion 2000 vs FIXED_OFF sofa 8000",
    [("SOFA", "FURN", 1, 15000), ("CUSHION", "ACC", 1, 2000)],
    [
        {"type": "BUY_X_GET_Y", "priority": 9,
         "buy_product_ids": ["SOFA"], "buy_quantity": 1,
         "get_product_ids": ["CUSHION"], "get_quantity": 1},
        {"type": "FIXED_OFF", "priority": 5,
         "product_ids": ["SOFA"], "amount_minor": 8000},
    ])

add("GW-05", "BXGY free belt 1500 vs PERCENT_OFF 50pct jeans 3000",
    [("JEANS", "APP", 2, 3000), ("BELT", "ACC", 1, 1500)],
    [
        {"type": "BUY_X_GET_Y", "priority": 10,
         "buy_product_ids": ["JEANS"], "buy_quantity": 2,
         "get_product_ids": ["BELT"], "get_quantity": 1},
        {"type": "PERCENT_OFF", "priority": 4,
         "product_ids": ["JEANS"], "percent": 50},
    ])

add("GW-06", "ORDER_THRESHOLD 40pct bypassed when PERCENT_OFF 30pct drops subtotal below threshold",
    [("SHIRT", "APP", 1, 6000)],
    [
        {"type": "PERCENT_OFF", "priority": 8,
         "product_ids": ["SHIRT"], "percent": 30},
        {"type": "ORDER_THRESHOLD", "priority": 5,
         "threshold_minor": 5000, "percent": 40},
    ])

add("GW-07", "Priority 10/15pct loses to priority 1/60pct on same dress",
    [("DRESS", "APP", 1, 5000)],
    [
        {"type": "PERCENT_OFF", "priority": 10, "product_ids": ["DRESS"], "percent": 15},
        {"type": "PERCENT_OFF", "priority": 1, "product_ids": ["DRESS"], "percent": 60},
    ])

add("GW-08", "BXGY free mouse 1000 vs PERCENT_OFF 40pct laptop 8000",
    [("LAPTOP", "TECH", 1, 20000), ("MOUSE", "TECH", 1, 1000)],
    [
        {"type": "BUY_X_GET_Y", "priority": 7,
         "buy_product_ids": ["LAPTOP"], "buy_quantity": 1,
         "get_product_ids": ["MOUSE"], "get_quantity": 1},
        {"type": "PERCENT_OFF", "priority": 4,
         "product_ids": ["LAPTOP"], "percent": 40},
    ])

# ── 32 non-greedy-wrong ────────────────────────────────────────────────────
add("GC-01", "PERCENT_OFF single unit 20pct",
    [("SHIRT", "APP", 1, 2000)],
    [{"type": "PERCENT_OFF", "priority": 5, "product_ids": ["SHIRT"], "percent": 20}])

add("GC-02", "FIXED_OFF 500 on single item",
    [("HAT", "ACC", 1, 2500)],
    [{"type": "FIXED_OFF", "priority": 5, "product_ids": ["HAT"], "amount_minor": 500}])

add("GC-03", "BXGY buy2get1 single product",
    [("MUG", "HOME", 3, 800)],
    [{"type": "BUY_X_GET_Y", "priority": 5,
      "buy_product_ids": ["MUG"], "buy_quantity": 2,
      "get_product_ids": ["MUG"], "get_quantity": 1}])

add("GC-04", "BUNDLE two items fixed price saves 400",
    [("TEA", "FOOD", 1, 1500), ("BISCUIT", "FOOD", 1, 500)],
    [{"type": "BUNDLE", "priority": 5,
      "items": [{"product_id": "TEA", "quantity": 1},
                {"product_id": "BISCUIT", "quantity": 1}],
      "bundle_price_minor": 1600}])

add("GC-05", "ORDER_THRESHOLD percent threshold met",
    [("JEANS", "APP", 1, 6000)],
    [{"type": "ORDER_THRESHOLD", "priority": 5,
      "threshold_minor": 5000, "percent": 10}])

add("GC-06", "ORDER_THRESHOLD not met subtotal below threshold",
    [("JEANS", "APP", 1, 3000)],
    [{"type": "ORDER_THRESHOLD", "priority": 5,
      "threshold_minor": 5000, "percent": 10}])

add("GC-07", "NTH_VISIT matches visit=3 nth=3 100pct off",
    [("COFFEE", "FOOD", 1, 500)],
    [{"type": "NTH_VISIT", "priority": 5, "nth": 3, "percent": 100}],
    visit_count=3)

add("GC-08", "NTH_VISIT no match visit=2 nth=3",
    [("COFFEE", "FOOD", 1, 500)],
    [{"type": "NTH_VISIT", "priority": 5, "nth": 3, "percent": 100}],
    visit_count=2)

add("GC-09", "LRM exact spread 333/333/334 and refund 666",
    [("PROD", "CAT", 1, 1000), ("PROD", "CAT", 1, 1000), ("PROD", "CAT", 1, 1000)],
    [{"type": "ORDER_THRESHOLD", "priority": 5,
      "threshold_minor": 2000, "amount_minor": 1000}])

add("GC-10", "ONCE_PER_30_DAYS order-level 20pct off",
    [("SHOES", "FOOT", 1, 5000)],
    [{"type": "ONCE_PER_30_DAYS", "priority": 5, "percent": 20}])

add("GC-11", "Exclusivity group picks 40pct over 20pct",
    [("COAT", "APP", 1, 10000)],
    [
        {"type": "PERCENT_OFF", "priority": 5, "product_ids": ["COAT"],
         "percent": 20, "exclusivity_group": "COAT_PROMO"},
        {"type": "PERCENT_OFF", "priority": 5, "product_ids": ["COAT"],
         "percent": 40, "exclusivity_group": "COAT_PROMO"},
    ])

add("GC-12", "Stackable 10pct plus 500 fixed combine",
    [("WATCH", "ACC", 1, 8000)],
    [
        {"type": "PERCENT_OFF", "priority": 5, "product_ids": ["WATCH"],
         "percent": 10, "stackable": True},
        {"type": "FIXED_OFF", "priority": 5, "product_ids": ["WATCH"],
         "amount_minor": 500, "stackable": True},
    ])

add("GC-13", "Zero discount no matching rules",
    [("SHIRT", "APP", 1, 2000)],
    [{"type": "PERCENT_OFF", "priority": 5, "product_ids": ["PANTS"], "percent": 20}])

add("GC-14", "Multiline LRM sum invariant PERCENT_OFF category APP 15pct",
    [("SHIRT", "APP", 2, 1500), ("PANTS", "APP", 1, 3000), ("BELT", "ACC", 1, 800)],
    [{"type": "PERCENT_OFF", "priority": 5, "category_ids": ["APP"], "percent": 15}])

add("GC-15", "BXGY buy3get1 on books",
    [("BOOK", "EDU", 4, 1200)],
    [{"type": "BUY_X_GET_Y", "priority": 5,
      "buy_product_ids": ["BOOK"], "buy_quantity": 3,
      "get_product_ids": ["BOOK"], "get_quantity": 1}])

add("GC-16", "BUNDLE three items",
    [("PAN", "KITCHEN", 1, 3000), ("LID", "KITCHEN", 1, 500),
     ("SPOON", "KITCHEN", 1, 300)],
    [{"type": "BUNDLE", "priority": 5,
      "items": [{"product_id": "PAN", "quantity": 1},
                {"product_id": "LID", "quantity": 1},
                {"product_id": "SPOON", "quantity": 1}],
      "bundle_price_minor": 3200}])

add("GC-17", "ORDER_THRESHOLD fixed amount 2000 off large order",
    [("SOFA", "FURN", 1, 20000)],
    [{"type": "ORDER_THRESHOLD", "priority": 5,
      "threshold_minor": 15000, "amount_minor": 2000}])

add("GC-18", "NTH_VISIT nth=5 visit=5 50pct off",
    [("PIZZA", "FOOD", 1, 1500)],
    [{"type": "NTH_VISIT", "priority": 5, "nth": 5, "percent": 50}],
    visit_count=5)

add("GC-19", "NTH_VISIT nth=5 visit=7 no match",
    [("PIZZA", "FOOD", 1, 1500)],
    [{"type": "NTH_VISIT", "priority": 5, "nth": 5, "percent": 50}],
    visit_count=7)

add("GC-20", "ONCE_PER_30_DAYS stackable with PERCENT_OFF",
    [("HEADPHONES", "TECH", 1, 8000)],
    [
        {"type": "ONCE_PER_30_DAYS", "priority": 5, "percent": 15, "stackable": True},
        {"type": "PERCENT_OFF", "priority": 3, "product_ids": ["HEADPHONES"],
         "percent": 10, "stackable": True},
    ])

add("GC-21", "Exclusivity group 3 rules picks 60pct",
    [("JACKET", "APP", 1, 6000)],
    [
        {"type": "PERCENT_OFF", "priority": 5, "product_ids": ["JACKET"],
         "percent": 20, "exclusivity_group": "J"},
        {"type": "PERCENT_OFF", "priority": 5, "product_ids": ["JACKET"],
         "percent": 60, "exclusivity_group": "J"},
        {"type": "PERCENT_OFF", "priority": 5, "product_ids": ["JACKET"],
         "percent": 40, "exclusivity_group": "J"},
    ])

add("GC-22", "Stackable PERCENT_OFF and FIXED_OFF different products",
    [("SHIRT", "APP", 1, 2000), ("SHOES", "FOOT", 1, 5000)],
    [
        {"type": "PERCENT_OFF", "priority": 5, "product_ids": ["SHIRT"],
         "percent": 20, "stackable": True},
        {"type": "FIXED_OFF", "priority": 5, "product_ids": ["SHOES"],
         "amount_minor": 1000, "stackable": True},
    ])

add("GC-23", "BXGY category match buy 2 SHIRT get 1 PANTS free",
    [("SHIRT", "APP", 2, 1500), ("PANTS", "APP", 1, 2000)],
    [{"type": "BUY_X_GET_Y", "priority": 5,
      "buy_product_ids": ["SHIRT"], "buy_quantity": 2,
      "get_product_ids": ["PANTS"], "get_quantity": 1}])

add("GC-24", "ORDER_THRESHOLD 15pct off large TV order",
    [("TV", "ELEC", 1, 50000)],
    [{"type": "ORDER_THRESHOLD", "priority": 5,
      "threshold_minor": 40000, "percent": 15}])

add("GC-25", "ONCE_PER_30_DAYS 25pct off tablet",
    [("TABLET", "TECH", 1, 15000)],
    [{"type": "ONCE_PER_30_DAYS", "priority": 5, "percent": 25}])

add("GC-26", "Two non-stackable PERCENT_OFF picks higher saving 35pct",
    [("COAT", "APP", 1, 4000)],
    [
        {"type": "PERCENT_OFF", "priority": 5, "product_ids": ["COAT"], "percent": 20},
        {"type": "PERCENT_OFF", "priority": 5, "product_ids": ["COAT"], "percent": 35},
    ])

add("GC-27", "BXGY two applications buy2get1 on 6 shoes",
    [("SHOE", "FOOT", 6, 2000)],
    [{"type": "BUY_X_GET_Y", "priority": 5,
      "buy_product_ids": ["SHOE"], "buy_quantity": 2,
      "get_product_ids": ["SHOE"], "get_quantity": 1}])

add("GC-28", "Stackable FIXED_OFF plus ORDER_THRESHOLD",
    [("FRIDGE", "APPL", 1, 30000)],
    [
        {"type": "FIXED_OFF", "priority": 5, "product_ids": ["FRIDGE"],
         "amount_minor": 2000, "stackable": True},
        {"type": "ORDER_THRESHOLD", "priority": 3,
         "threshold_minor": 25000, "percent": 5},
    ])

add("GC-29", "PERCENT_OFF 100pct item fully free",
    [("GIFT", "SPEC", 1, 500)],
    [{"type": "PERCENT_OFF", "priority": 5, "product_ids": ["GIFT"], "percent": 100}])

add("GC-30", "Exclusivity group plus stackable other product",
    [("SHIRT", "APP", 1, 2000), ("PANTS", "APP", 1, 3000)],
    [
        {"type": "PERCENT_OFF", "priority": 5, "product_ids": ["SHIRT"],
         "percent": 20, "exclusivity_group": "SHIRT_GRP"},
        {"type": "PERCENT_OFF", "priority": 5, "product_ids": ["SHIRT"],
         "percent": 40, "exclusivity_group": "SHIRT_GRP"},
        {"type": "PERCENT_OFF", "priority": 5, "product_ids": ["PANTS"],
         "percent": 30, "stackable": True},
    ])

add("GC-31", "PERCENT_OFF category APP 10pct multiline three products",
    [("SHIRT", "APP", 1, 2000), ("PANTS", "APP", 1, 3000), ("SHOES", "FOOT", 1, 4000)],
    [{"type": "PERCENT_OFF", "priority": 5, "category_ids": ["APP"], "percent": 10}])

add("GC-32", "BXGY buy1get1 on 4 gloves two applications",
    [("GLOVE", "ACC", 4, 500)],
    [{"type": "BUY_X_GET_Y", "priority": 5,
      "buy_product_ids": ["GLOVE"], "buy_quantity": 1,
      "get_product_ids": ["GLOVE"], "get_quantity": 1}])

print(f"\nTotal cases: {len(CASES)}")
print(f"Greedy-wrong: {sum(1 for c in CASES if c['greedy_wrong'])}")
print(f"Non-greedy-wrong: {sum(1 for c in CASES if not c['greedy_wrong'])}")

# Write JSON
import os
os.makedirs("tests/golden", exist_ok=True)
with open("tests/golden/carts.json", "w") as f:
    json.dump(CASES, f, indent=2)
print("Written tests/golden/carts.json")

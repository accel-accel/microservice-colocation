# Experiment locustfile for the co-location study (task 3/4).
# One User class per behaviour; run exactly ONE class per experiment, e.g.
#   locust -f locustfile.py ... BrowseProductUser
# Wait time: exponential inter-arrival with mean MEAN_WAIT seconds (env, default 1.0).
# Each user keeps its own cookie jar (FastHttpSession), i.e. its own shop_session-id.
import os
import random
import time

from locust import FastHttpUser, task, events

MEAN_WAIT = float(os.environ.get("MEAN_WAIT", "1.0"))

# 9 product ids from microservices-demo/src/productcatalogservice/products.json
PRODUCTS = [
    "0PUK6V6EV0", "1YMWWN1N4O", "2ZYFJ3GM2N", "66VCHSJNUP", "6E92ZMYYFZ",
    "9SIQT8TOJO", "L9ECAV7KIM", "LS4PSXUNUM", "OLJCESPC7Z",
]

# Fixed valid checkout form (values from frontend/templates/cart.html defaults;
# card 4432801561520454 is VISA, accepted by paymentservice/charge.js).
CHECKOUT_FORM = {
    "email": "someone@example.com",
    "street_address": "1600 Amphitheatre Parkway",
    "zip_code": "94043",
    "city": "Mountain View",
    "state": "CA",
    "country": "United States",
    "credit_card_number": "4432801561520454",
    "credit_card_expiration_month": "1",
    "credit_card_expiration_year": str(time.gmtime().tm_year + 1),
    "credit_card_cvv": "672",
}


# --- raw per-request recorder (only inside the timed window) -----------------------
# /stats/reset fires events.reset_stats -> start a NEW /tmp/raw.csv and begin recording.
# /stop fires events.test_stop -> stop recording and flush. Warm-up requests are never
# written because recording only starts at the reset. Columns: name,response_time_ms,ok
RAW_PATH = os.environ.get("RAW_PATH", "/tmp/raw.csv")
_raw = {"f": None}


@events.reset_stats.add_listener
def _raw_start(**_kw):
    if _raw["f"] is not None:
        _raw["f"].close()
    _raw["f"] = open(RAW_PATH, "w", buffering=1)
    _raw["f"].write("name,response_time_ms,ok\n")


@events.test_stop.add_listener
def _raw_stop(**_kw):
    if _raw["f"] is not None:
        _raw["f"].close()
        _raw["f"] = None


@events.request.add_listener
def _raw_record(name, response_time, exception=None, **_kw):
    f = _raw["f"]
    if f is not None:
        f.write(f"{name},{response_time:.3f},{0 if exception else 1}\n")


def exp_wait(user):
    """Exponentially distributed think time, mean MEAN_WAIT seconds."""
    return random.expovariate(1.0 / MEAN_WAIT)


def _check(resp, label):
    """Fail the sample unless the final response is HTTP 200."""
    if resp.status_code != 200:
        resp.failure(f"{label}: HTTP {resp.status_code}")
    else:
        resp.success()


class BrowseProductUser(FastHttpUser):
    """BrowseProduct: GET /product/<id>."""
    wait_time = exp_wait

    @task
    def browse_product(self):
        pid = random.choice(PRODUCTS)
        with self.client.get(f"/product/{pid}", name="BrowseProduct",
                             catch_response=True) as r:
            _check(r, "BrowseProduct")


class ViewCartUser(FastHttpUser):
    """ViewCart with k=0: this user never adds items, so its cart is always empty."""
    wait_time = exp_wait

    @task
    def view_cart(self):
        with self.client.get("/cart", name="ViewCart", catch_response=True) as r:
            _check(r, "ViewCart")


class CheckoutUser(FastHttpUser):
    """Checkout with k=1: GET /product/<id> -> POST /cart (1 item) -> POST /cart/checkout.
    Checkout empties the cart (checkoutservice main.go:263), so every iteration starts
    with an empty cart and the order always contains exactly 1 line item (k=1).
    Each step is reported separately (Checkout:1-browse/2-add/3-place). The synthetic
    entry 'Checkout:total' = SUM of the three steps' response times (no think time
    between steps; the three requests are issued back-to-back).
    POST /cart uses allow_redirects=False: it answers 302 to /cart, following it
    would add an extra ViewCart that is not part of the behaviour.
    If any step fails, the cookie jar is cleared so the next iteration gets a new
    shop_session-id (= new, empty cart) and k stays 1."""
    wait_time = exp_wait

    @task
    def checkout(self):
        pid = random.choice(PRODUCTS)
        total_ms = 0.0
        ok = True

        with self.client.get(f"/product/{pid}", name="Checkout:1-browse",
                             catch_response=True) as r:
            _check(r, "Checkout:1-browse")
            total_ms += r.request_meta["response_time"]
            ok = r.status_code == 200

        if ok:
            with self.client.post("/cart", data={"product_id": pid, "quantity": "1"},
                                  name="Checkout:2-add", allow_redirects=False,
                                  catch_response=True) as r:
                total_ms += r.request_meta["response_time"]
                if r.status_code == 302:
                    r.success()
                else:
                    ok = False
                    r.failure(f"Checkout:2-add: HTTP {r.status_code}")

        if ok:
            with self.client.post("/cart/checkout", data=CHECKOUT_FORM,
                                  name="Checkout:3-place", catch_response=True) as r:
                _check(r, "Checkout:3-place")
                total_ms += r.request_meta["response_time"]
                ok = r.status_code == 200

        exc = None
        if not ok:
            exc = Exception("one of the 3 checkout steps failed")
            # FastHttpSession keeps cookies in .cookiejar (http.cookiejar.CookieJar);
            # it has no .cookies attribute.
            self.client.cookiejar.clear()
        events.request.fire(request_type="FLOW", name="Checkout:total",
                            response_time=total_ms, response_length=0,
                            exception=exc, context={})

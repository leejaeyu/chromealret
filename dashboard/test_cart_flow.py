from django.test import SimpleTestCase

from app.parsers.page_parser import PageParser
from .cart_service import _authentication_challenge, _cart_contains_product, _keyboard, _login_form, _variation_id, mask_email


class CartFlowParserTests(SimpleTestCase):
    def test_extracts_product_options_and_image(self):
        html = '''
        <div class="container product-detail" data-pid="SKU-1">
          <span class="product-metadata" data-pid="SKU-1" data-name="BOXER BRIEF" data-price="95.00"></span>
          <img data-large-img="/images/item.jpg" />
          <button class="swatch-attribute colorVal-attribute" data-value="BLK">BLACK</button>
          <button class="swatch-attribute size-attribute" data-value="MED">M</button>
          <input class="add-to-cart-url" value="/Cart-AddProduct" />
        </div>'''
        product = PageParser().extract_product_details(html, "https://www.chromehearts.com/item/SKU-1.html")
        self.assertEqual(product["product_id"], "SKU-1")
        self.assertEqual(product["name"], "BOXER BRIEF")
        self.assertEqual(product["colors"][0]["value"], "BLK")
        self.assertEqual(product["sizes"][0]["label"], "M")
        self.assertEqual(product["image_url"], "https://www.chromehearts.com/images/item.jpg")

    def test_extracts_variation_codes_from_chrome_hearts_buttons(self):
        product = PageParser().extract_product_details(
            '<div class="product-metadata" data-pid="SKU-1" data-name="ITEM"></div>'
            '<button class="swatch-attribute colorVal-attribute" aria-label="Select Color Black / White" '
            'aria-describedby="WNB" data-url="/variation?color=WNB">selected</button>'
            '<button class="swatch-attribute size-attribute" aria-label="Select Size M" '
            'aria-describedby="MED" data-url="/variation?size=MED">M</button>',
            "https://www.chromehearts.com/item/SKU-1.html",
        )
        self.assertEqual(product["colors"][0]["label"], "Black / White")
        self.assertEqual(product["colors"][0]["value"], "WNB")
        self.assertEqual(product["sizes"][0]["value"], "MED")

    def test_strips_selected_from_size_labels_and_normalizes_variation_json(self):
        product = PageParser().extract_product_details(
            '<div class="product-metadata" data-pid="SKU-1" data-name="ITEM"></div>'
            '<button class="swatch-attribute size-attribute" aria-label="Select Size S" '
            'aria-describedby="SML" data-url="/variation?size=SML">S selected</button>',
            "https://www.chromehearts.com/item/SKU-1.html",
        )
        self.assertEqual(product["sizes"][0]["label"], "S")
        normalized = PageParser().extract_variation_details({"product": {"id": "SKU-1-MED", "available": True, "readyToOrder": True, "variationAttributes": [
            {"id": "colorVal", "values": [{"value": "WNB", "displayValue": "Black / White", "selected": True, "selectable": True, "url": "/v"}]},
            {"id": "size", "values": [{"value": "MED", "displayValue": "M", "selected": True, "selectable": True, "url": "/v"}]},
        ]}}, "https://www.chromehearts.com/item/SKU-1.html")
        self.assertEqual(normalized["colors"][0]["label"], "Black / White")
        self.assertEqual(normalized["sizes"][0]["label"], "M")

    def test_keyboard_uses_option_codes_not_urls_or_state(self):
        request = type("Request", (), {"callback_nonce": "nonce"})()
        markup = _keyboard([
            {"label": "S selected", "value": "SML", "url": "https://example.com/v", "available": True},
            {"label": "selected", "value": "MED", "url": "https://example.com/v", "available": True},
        ], "size", request)
        buttons = markup["inline_keyboard"][0]
        self.assertEqual([button["text"] for button in buttons], ["S", "M"])
        self.assertNotIn("selected", str(markup).casefold())
        self.assertNotIn("https://", str(markup))

    def test_verifies_variation_and_cart_contents(self):
        class Response:
            def json(self):
                return {"product": {"id": "SKU-1-MED"}}

        self.assertEqual(_variation_id(Response()), "SKU-1-MED")
        self.assertTrue(_cart_contains_product("<div class='line-item'>SKU-1-MED ITEM</div>", "SKU-1-MED", "SKU-1", "ITEM"))
        self.assertFalse(_cart_contains_product("<div class='cart-empty'>Your shopping bag is empty</div>", "SKU-1-MED", "SKU-1", "ITEM"))

    def test_email_is_masked(self):
        self.assertEqual(mask_email("abigail@gmail.com"), "ab***@gmail.com")
        self.assertEqual(mask_email("a@example.com"), "a***@example.com")

    def test_generic_captcha_script_is_not_treated_as_auth_challenge(self):
        self.assertIsNone(_authentication_challenge("<script src='/captcha.js'></script>"))
        self.assertEqual(
            _authentication_challenge("<div class='g-recaptcha' data-sitekey='key'></div>"),
            "추가 인증이 필요한 Chrome Hearts 계정입니다.",
        )

    def test_extracts_current_chrome_hearts_login_form(self):
        action, fields = _login_form(
            '<form action="/on/demandware.store/Sites-ChromeHearts-Site/en_US/Account-Login?rurl=1">'
            '<input type="hidden" name="csrf_token" value="csrf">'
            '<input name="dwfrm_profile_customer_email">'
            '<input name="loginPassword">'
            '</form>',
            "https://www.chromehearts.com/login",
        )
        self.assertEqual(
            action,
            "https://www.chromehearts.com/on/demandware.store/Sites-ChromeHearts-Site/en_US/Account-Login?rurl=1",
        )
        self.assertEqual(fields["csrf_token"], "csrf")
        self.assertIn("dwfrm_profile_customer_email", fields)

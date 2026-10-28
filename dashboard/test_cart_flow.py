from django.test import SimpleTestCase

from app.parsers.page_parser import PageParser
from .cart_service import mask_email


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

    def test_email_is_masked(self):
        self.assertEqual(mask_email("abigail@gmail.com"), "ab***@gmail.com")
        self.assertEqual(mask_email("a@example.com"), "a***@example.com")

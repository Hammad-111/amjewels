"""Static page copy (policies and FAQs). Edit text here."""

POLICIES = {
    "shipping": {
        "title": "Shipping Policy",
        "sections": [
            ("p", "We deliver nationwide across Pakistan through trusted courier partners including TCS, Leopards and PostEx."),
            ("h", "Delivery timelines"),
            ("ul", ["Lahore, Islamabad & Rawalpindi: 1 – 2 working days.",
                    "Karachi & major cities: 2 – 3 working days.",
                    "Other towns & remote areas: 3 – 5 working days."]),
            ("h", "Shipping charges"),
            ("p", "Standard nationwide shipping is {shipping_fee}. Delivery is free on orders of {free_threshold} or more (after any discount)."),
        ],
    },
    "returns": {
        "title": "Return & Exchange Policy",
        "sections": [
            ("p", "Every order is inspected before dispatch. If something is not right, we will make it right."),
            ("h", "7-day easy exchange"),
            ("ul", ["Exchanges are accepted within 7 days of delivery if an item arrives damaged or if you need a different ring size.",
                    "Items must be unworn and returned in the original AM Jewels packaging.",
                    "For hygiene reasons, earrings cannot be exchanged once unsealed unless defective on arrival."]),
            ("p", "To start an exchange, message us on WhatsApp ({phone}) with your Order ID and an unboxing photo or video."),
        ],
    },
    "privacy": {
        "title": "Privacy Policy",
        "sections": [
            ("p", "AM Jewels respects your privacy and protects your personal information."),
            ("p", "Details collected at checkout (name, phone number, email and delivery address) are used only to process your order, share tracking updates and deliver your parcel. We never sell customer data or share it with third-party marketers. Couriers receive only what they need to deliver your parcel."),
            ("p", "This website does not use advertising trackers. To ask us to delete your order information, contact us at {email}."),
        ],
    },
    "terms": {
        "title": "Terms & Conditions",
        "sections": [
            ("p", "By placing an order on shopamjewels.com you agree to the following terms."),
            ("ul", ["All prices are in Pakistani Rupees (PKR) and may change without notice. The price at the time you place the order applies.",
                    "For Cash on Delivery orders, please be available at the address and phone number provided. We may call to confirm before dispatch.",
                    "For Easypaisa and bank-transfer orders, dispatch happens after payment is verified.",
                    "Product photos are for illustration; slight colour variations may occur due to screens and lighting.",
                    "We may cancel an order if an item becomes unavailable or the details provided cannot be verified, with a full refund of any payment received."]),
        ],
    },
}

FAQS = [
    ("Is AM Jewels jewellery really tarnish-free and waterproof?",
     "Our pieces are made from 316L stainless steel with 18K PVD gold plating, designed for daily wear in water, humidity and routine use without turning your skin green. Like all fine jewellery, avoid harsh chemicals, perfume sprayed directly on the piece and abrasive scrubbing to keep it looking its best."),
    ("Do you offer Cash on Delivery?",
     "Yes. Cash on Delivery is available across Pakistan, alongside Easypaisa and bank transfer."),
    ("Does my order come in gift packaging?",
     "Every order arrives in our signature AM Jewels packaging, ready for gifting or safekeeping."),
    ("How long does delivery take?",
     "Usually 1–2 working days in Lahore, Islamabad and Rawalpindi, 2–3 days to Karachi and other major cities, and 3–5 days elsewhere."),
    ("How can I contact AM Jewels?",
     "WhatsApp or call {phone}, email {email}, or message @{instagram} on Instagram."),
]

"""How titles come out in Hebrew (brands stay in English). Prints only, posts nothing."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import bot
AMZ = ["Cole Haan Men's Grand Atlantic Sneaker", "Tommy Hilfiger Solid Cate Sweater", "Champion Men's Powerblend Pullover Hoodie",
       "Under Armour Women's Rival Fleece Hoodie", "Skechers Men's Summits High Range Slip-in", "Wrangler Men's Quilted Lined Jacket with Sherpa Hood",
       "Reebok Princess Sneakers for Women, Comfortable Walking or Tennis Shoes", "Calvin Klein Women's Estelle Novelty Crossbody",
       "Bruno Marc Men's Casual Oxfords Cushioned Derby Dress Shoes", "OLEVS Men's Stainless Steel Chronograph Watch", "Levi's Men's 505 Regular Fit Jeans",
       "The North Face Women's Puffer Jacket", "Garmin 18 mm Quick Release Band French Gray", "3 Pack Mens Ribbed Polo Shirts Short Sleeve",
       "KitchenAid Classic Mixing Bowls, Set of 3", "Crocs Unisex Adult Classic Clog", "Women's Slip On Shoes, Comfortable Loafers",
       "Logitech Lift Vertical Ergonomic Wireless Mouse, Graphite", "Edifier R1280DB Powered Bluetooth Bookshelf Speakers",
       "U.S. POLO ASSN. Women's Crew Neck Sweaters", "LovinPet Dog Pajamas Fleece", "Ray-Ban womens Rb3747 Round Sunglasses"]
ALI = ["Baseus 65W GaN Charger for iPhone 17 Samsung Xiaomi", "2026 Xiaomi Mijia High Pressure Shower Head One Hand Control",
       "Phone Case for Samsung Galaxy S26 Ultra Shockproof", "Car Seat Gap Filler Organizer Cup Holder"]
for t in AMZ:
    print("AMZ", t, "=>", bot.he_title(t))
for t in ALI:
    print("ALI", t, "=>", bot.to_hebrew(t))
print("FAILED", bot._he_failed)

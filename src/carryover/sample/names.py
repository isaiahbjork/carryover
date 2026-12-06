"""Name, company and place lists for the sample generator.

Frequencies are rough: earlier entries are drawn more often (a Zipf-like weight), so common names collide the way
they do in real CRMs. Phone numbers use the 555-01XX range, which is reserved for fiction in North America, and the
Ofcom drama range in London, so no generated number belongs to anyone.
"""

FIRST = """
James Mary Michael Patricia Robert Jennifer John Linda David Elizabeth William Barbara Richard Susan Joseph Jessica
Thomas Sarah Christopher Karen Charles Lisa Daniel Nancy Matthew Betty Anthony Sandra Mark Margaret Donald Ashley
Steven Kimberly Andrew Emily Paul Donna Joshua Michelle Kenneth Carol Kevin Amanda Brian Melissa George Deborah
Timothy Stephanie Ronald Rebecca Jason Sharon Edward Laura Jeffrey Cynthia Ryan Dorothy Jacob Amy Gary Kathleen
Nicholas Angela Eric Shirley Jonathan Emma Stephen Brenda Larry Pamela Justin Nicole Scott Anna Brandon Samantha
Benjamin Katherine Samuel Christine Gregory Debra Alexander Rachel Patrick Carolyn Frank Janet Raymond Maria Jack
Olivia Dennis Heather Jerry Helen Tyler Catherine Aaron Diane Jose Julie Adam Victoria Nathan Joyce Henry Lauren
Zachary Kelly Douglas Christina Peter Ruth Kyle Joan Noah Virginia Ethan Judith Jeremy Evelyn Christian Hannah
Walter Andrea Keith Megan Austin Cheryl Roger Jacqueline Terry Madison Sean Teresa Gerald Abigail Carl Sophia
Dylan Martha Harold Sara Jordan Gloria Jesse Janice Bryan Kathryn Lawrence Ann Arthur Isabella Gabriel Judy Bruce
Charlotte Logan Julia Billy Grace Joe Amber Alan Alice Juan Jean Elijah Denise Willie Frances Albert Danielle
Wayne Marilyn Randy Natalie Mason Beverly Vincent Diana Liam Brittany Roy Theresa Bobby Kayla Caleb Alexis Bradley
Doris Russell Lori Lucas Tiffany Priya Wei Mei Hiroshi Yuki Aarav Ananya Mohammed Fatima Omar Aisha Chidi Ngozi
Kwame Amara Mateo Camila Santiago Valentina Diego Lucia Andres Sofia Javier Elena Luis Carmen Miguel Rosa Tran
Minh Linh Duc Thanh Jin Hana Sung Ji-woo Arjun Divya Rohan Kavya Sanjay Neha Dmitri Olga Ivan Katya Lars Ingrid
Sven Astrid Niamh Siobhan Declan Aoife Kenji Akiko Raj Sunita Tomasz Agnieszka Piotr Zofia
""".split()

LAST = (
    """
Smith Johnson Williams Brown Jones Garcia Miller Davis Rodriguez Martinez Hernandez Lopez Gonzalez Wilson Anderson
Thomas Taylor Moore Jackson Martin Lee Perez Thompson White Harris Sanchez Clark Ramirez Lewis Robinson Walker
Young Allen King Wright Scott Torres Nguyen Hill Flores Green Adams Nelson Baker Hall Rivera Campbell Mitchell
Carter Roberts Gomez Phillips Evans Turner Diaz Parker Cruz Edwards Collins Reyes Stewart Morris Morales Murphy
Cook Rogers Gutierrez Ortiz Morgan Cooper Peterson Bailey Reed Kelly Howard Ramos Kim Cox Ward Richardson Watson
Brooks Chavez Wood James Bennett Gray Mendoza Ruiz Hughes Price Alvarez Castillo Sanders Patel Myers Long Ross
Foster Jimenez Powell Jenkins Perry Russell Sullivan Bell Coleman Butler Henderson Barnes Gonzales Fisher
Vasquez Simmons Romero Jordan Patterson Alexander Hamilton Graham Reynolds Griffin Wallace Moreno West Cole
Hayes Bryant Herrera Gibson Ellis Tran Medina Aguilar Stevens Murray Ford Castro Marshall Owens Harrison Fernandez
McDonald Woods Washington Kennedy Wells Vargas Henry Chen Freeman Webb Tucker Guzman Burns Crawford Olson Simpson
Porter Hunter Gordon Mendez Silva Shaw Snyder Mason Dixon Munoz Hunt Hicks Holmes Palmer Wagner Black Robertson
Boyd Rose Stone Salazar Fox Warren Mills Meyer Rice Schmidt Garza Daniels Ferguson Nichols Stephens Soto Weaver
Ryan Gardner Payne Grant Dunn Kelley Spencer Hawkins Arnold Pierce Vazquez Hansen Peters Santos Hart Bradley
Knight Elliott Cunningham Duncan Armstrong Hudson Carroll Lane Riley Andrews Alvarado Ray Delgado Berry Perkins
Hoffman Johnston Matthews Pena Richards Contreras Willis Carpenter Lawrence Sandoval Okafor Adeyemi Mensah Osei
Nwosu Balogun Chukwu Diallo Haddad Khalil Nasser Rahman Hussain Siddiqui Iyer Raman Sharma Gupta Reddy Kapoor
Mehta Joshi Desai Banerjee Wang Li Zhang Liu Yang Huang Zhao Wu Zhou Xu Sun Ma Zhu Hu Lin Park Choi Jung Kang
Cho Yoon Jang Lim Han Tanaka Suzuki Watanabe Yamamoto Nakamura Kobayashi Sato Ito Pham Hoang Vu Dang Bui Do Ngo
Lindqvist Johansson Nilsson Larsen Berg Halvorsen Kowalski Nowak Wisniewski Wojcik Kaminski Novak Horvat Petrov
Ivanova Volkov Sokolov Popescu Ionescu Papadopoulos Georgiou Rossi Russo Ferrari Esposito Bianchi Romano Colombo
Ricci Marino Greco Bruno Gallo Conti Costa Fontaine Dubois Lefebvre Moreau Laurent Girard Bonnet Mercier Dupont
Schneider Fischer Weber Becker Schulz Koch Richter Klein Wolf Neumann Schwarz Zimmermann Braun Hofmann Hartmann
O'Brien O'Connor O'Neill Byrne Doyle Gallagher Kavanagh Brennan Quinn McCarthy MacLeod Fraser Campbell-Hughes
""".split()
    + ["St. Clair", "De La Cruz", "Van Dyke"]
)

# Nicknames the generator uses. Most are in the matcher's table (src/carryover/match/nicknames.py); a few are not,
# on purpose, so the eval measures what happens to a nickname the matcher has never seen.
NICKNAMES = {
    "Robert": ["Bob", "Rob", "Bobby"],
    "William": ["Bill", "Will", "Billy"],
    "Elizabeth": ["Liz", "Beth", "Betsy"],
    "Katherine": ["Kate", "Kathy", "Kit"],
    "Michael": ["Mike"],
    "James": ["Jim", "Jimmy"],
    "Daniel": ["Dan", "Danny"],
    "Christopher": ["Chris"],
    "Alexander": ["Alex"],
    "Thomas": ["Tom", "Tommy"],
    "Jennifer": ["Jen", "Jenny"],
    "Samantha": ["Sam"],
    "Samuel": ["Sam"],
    "Matthew": ["Matt"],
    "Nicholas": ["Nick"],
    "Anthony": ["Tony"],
    "Steven": ["Steve"],
    "Stephen": ["Steve"],
    "David": ["Dave"],
    "Joseph": ["Joe"],
    "Patricia": ["Pat", "Patty", "Trish"],
    "Patrick": ["Pat"],
    "Rebecca": ["Becky"],
    "Andrew": ["Andy", "Drew"],
    "Benjamin": ["Ben"],
    "Gregory": ["Greg"],
    "Jeffrey": ["Jeff"],
    "Kimberly": ["Kim"],
    "Margaret": ["Peggy", "Maggie", "Meg"],
    "Susan": ["Sue"],
    "Edward": ["Ed", "Ted", "Eddie"],
    "Richard": ["Rick", "Rich"],
    "Jonathan": ["Jon"],
    "Timothy": ["Tim"],
    "Kenneth": ["Ken"],
    "Ronald": ["Ron"],
    "Donald": ["Don"],
    "Lawrence": ["Larry"],
    "Victoria": ["Vicky", "Tori"],
    "Catherine": ["Cathy", "Kate"],
    "Deborah": ["Debbie", "Deb"],
    "Pamela": ["Pam"],
    "Christine": ["Chris", "Chrissy"],
    "Zachary": ["Zach"],
    "Raymond": ["Ray"],
    "Gerald": ["Gerry"],
    "Douglas": ["Doug"],
    "Abigail": ["Abby"],
    "Jacqueline": ["Jackie"],
    "Dmitri": ["Dima"],
    "Santiago": ["Santi"],
}

JOB_TITLES = [
    ("Owner", 14),
    ("Office Manager", 12),
    ("Purchasing Manager", 10),
    ("Operations Manager", 9),
    ("General Manager", 8),
    ("Facilities Manager", 7),
    ("Buyer", 6),
    ("Executive Chef", 4),
    ("Accounts Payable", 4),
    ("Director of Operations", 4),
    ("Procurement Specialist", 3),
    ("Maintenance Supervisor", 3),
    ("Store Manager", 3),
    ("Practice Manager", 3),
    ("Warehouse Lead", 2),
    ("Administrative Assistant", 3),
    ("Co-Founder", 2),
    ("Head of Supply Chain", 1),
    ("CFO", 1),
    ("Kitchen Manager", 2),
    ("Property Manager", 3),
    ("Front Desk Lead", 1),
    ("Plant Manager", 1),
]

# What Larkspur's customers do, and the words their names are built from.
INDUSTRIES = [
    ("Restaurant Group", "food"),
    ("Brewing", "food"),
    ("Bakery", "food"),
    ("Coffee Roasters", "food"),
    ("Catering", "food"),
    ("Foods", "food"),
    ("Kitchen", "food"),
    ("Hospitality", "hospitality"),
    ("Hotels", "hospitality"),
    ("Property Management", "property"),
    ("Realty Partners", "property"),
    ("Dental", "health"),
    ("Family Medicine", "health"),
    ("Veterinary Clinic", "health"),
    ("Physical Therapy", "health"),
    ("Mechanical", "trades"),
    ("Auto Care", "trades"),
    ("Plumbing", "trades"),
    ("Logistics", "industrial"),
    ("Fulfillment", "industrial"),
    ("Manufacturing", "industrial"),
    ("Fabrication", "industrial"),
    ("Fitness", "services"),
    ("Salon & Spa", "services"),
    ("Cleaning Services", "services"),
    ("Academy", "education"),
    ("Montessori School", "education"),
    ("Floral", "retail"),
    ("Market", "retail"),
    ("Outfitters", "retail"),
    ("Supply", "retail"),
]

PLACE_WORDS = """
Cedar Ridge Harbor Point Bluestem Northgate Juniper Ironwood Kettle Creek Millbrook Riverbend Stonegate Copper
Hollow Oak Willow Bend Summit Granite Peak Brightwater Fox Run Lakeshore Prairie Wind Redwood Silver Lake
Pine Hill Maple Grove Eastside Westfield Southpoint Highland Meadowlark Old Mill Union Square Canal Street
Market Street Elm Street Front Range Blue Heron Sandstone Thistle Larkhill Ashford Briar Patch Crescent
Driftwood Evergreen Fairview Golden Hour Hawthorne Lantern Marigold Nettle Orchard Pebble Quarry Rookwood
Saltbox Timberline Upland Vesper Wildflower Yarrow Zephyr Anchor Beacon Compass Harvest Ember Foundry
""".split()

LEGAL_SUFFIXES = ["", "", "", " Inc.", " LLC", " Co.", ", Inc.", " Corp.", " Group", " Ltd."]

# Metro areas: (city, state or province, country, area codes, weight).
PLACES = [
    ("Denver", "CO", "US", ["303", "720", "983"], 9),
    ("Boulder", "CO", "US", ["303"], 3),
    ("Colorado Springs", "CO", "US", ["719"], 4),
    ("Salt Lake City", "UT", "US", ["801", "385"], 5),
    ("Phoenix", "AZ", "US", ["602", "480", "623"], 7),
    ("Tucson", "AZ", "US", ["520"], 3),
    ("Albuquerque", "NM", "US", ["505"], 3),
    ("Austin", "TX", "US", ["512", "737"], 7),
    ("Dallas", "TX", "US", ["214", "469", "972", "945"], 8),
    ("Houston", "TX", "US", ["713", "281", "832", "346"], 8),
    ("San Antonio", "TX", "US", ["210", "726"], 4),
    ("Oklahoma City", "OK", "US", ["405", "572"], 3),
    ("Kansas City", "MO", "US", ["816", "913"], 4),
    ("St. Louis", "MO", "US", ["314", "636"], 4),
    ("Omaha", "NE", "US", ["402", "531"], 3),
    ("Minneapolis", "MN", "US", ["612", "952", "763", "651"], 6),
    ("Chicago", "IL", "US", ["312", "773", "872", "708", "630", "847"], 9),
    ("Milwaukee", "WI", "US", ["414", "262"], 4),
    ("Madison", "WI", "US", ["608"], 2),
    ("Detroit", "MI", "US", ["313", "248", "586", "734"], 5),
    ("Grand Rapids", "MI", "US", ["616"], 3),
    ("Columbus", "OH", "US", ["614", "380"], 4),
    ("Cleveland", "OH", "US", ["216", "440"], 4),
    ("Cincinnati", "OH", "US", ["513"], 3),
    ("Indianapolis", "IN", "US", ["317", "463"], 4),
    ("Louisville", "KY", "US", ["502"], 3),
    ("Nashville", "TN", "US", ["615", "629"], 5),
    ("Atlanta", "GA", "US", ["404", "678", "770", "470"], 7),
    ("Charlotte", "NC", "US", ["704", "980"], 5),
    ("Raleigh", "NC", "US", ["919", "984"], 4),
    ("Richmond", "VA", "US", ["804"], 3),
    ("Washington", "DC", "US", ["202"], 4),
    ("Baltimore", "MD", "US", ["410", "443", "667"], 3),
    ("Philadelphia", "PA", "US", ["215", "267", "445"], 5),
    ("Pittsburgh", "PA", "US", ["412", "878"], 3),
    ("New York", "NY", "US", ["212", "646", "718", "917", "347", "929", "332"], 9),
    ("Boston", "MA", "US", ["617", "857", "781"], 6),
    ("Providence", "RI", "US", ["401"], 2),
    ("Portland", "OR", "US", ["503", "971"], 5),
    ("Seattle", "WA", "US", ["206", "425", "253"], 7),
    ("Spokane", "WA", "US", ["509"], 2),
    ("Boise", "ID", "US", ["208", "986"], 3),
    ("Sacramento", "CA", "US", ["916", "279"], 3),
    ("San Francisco", "CA", "US", ["415", "628"], 5),
    ("Oakland", "CA", "US", ["510", "341"], 3),
    ("San Jose", "CA", "US", ["408", "669"], 3),
    ("Los Angeles", "CA", "US", ["213", "323", "310", "424", "818", "747"], 8),
    ("San Diego", "CA", "US", ["619", "858", "760"], 5),
    ("Las Vegas", "NV", "US", ["702", "725"], 4),
    ("Reno", "NV", "US", ["775"], 2),
    ("Miami", "FL", "US", ["305", "786"], 5),
    ("Tampa", "FL", "US", ["813", "656"], 4),
    ("Orlando", "FL", "US", ["407", "689"], 4),
    ("New Orleans", "LA", "US", ["504"], 3),
    ("Toronto", "ON", "CA", ["416", "647"], 3),
    ("Vancouver", "BC", "CA", ["604"], 2),
    ("Calgary", "AB", "CA", ["403"], 2),
    ("London", "", "GB", ["20"], 1),
]

FREE_MAIL = [
    ("gmail.com", 10),
    ("yahoo.com", 3),
    ("outlook.com", 2),
    ("hotmail.com", 2),
    ("icloud.com", 2),
    ("aol.com", 1),
    ("comcast.net", 1),
]

ROLE_LOCALS = ["purchasing", "orders", "office", "info", "accounts", "admin", "facilities", "frontdesk"]

OWNERS_PD = ["Maya Lindgren", "Owen Pruitt", "Rafael Ortega", "Hollis Grant", "Tessa Vaughn"]
OWNERS_HS = [
    "Maya Lindgren",
    "Owen Pruitt",
    "Rafael Ortega",
    "Hollis Grant",
    "Tessa Vaughn",
    "Jae Moon",
    "Marketing Team",
]

SHOWS = [
    ("Foodservice Expo 2024", "2024-05-18"),
    ("Packaging Week 2024", "2024-11-03"),
    ("Clean Facilities Show 2024", "2024-11-12"),
    ("Restaurant Expo West 2025", "2025-03-09"),
    ("Foodservice Expo 2025", "2025-05-17"),
    ("Facilities Summit 2025", "2025-09-23"),
    ("Clean Facilities Show 2025", "2025-11-18"),
    ("Restaurant Expo West 2026", "2026-03-08"),
    ("Foodservice Expo 2026", "2026-05-16"),
    ("Facilities Summit 2026", "2026-09-22"),
]

PRODUCTS = [
    "16oz hot cups",
    "12oz kraft cups",
    "dome lids",
    "nitrile gloves (L)",
    "nitrile gloves (M)",
    "2-ply towels",
    "C-fold towels",
    "trash liners 40-45gal",
    "compostable clamshells",
    "deli containers",
    "foam-free bowls",
    "floor cleaner concentrate",
    "hand soap refills",
    "sanitizer wipes",
    "kraft bags",
    "corrugated mailers",
    "stretch wrap",
    "packing tape",
    "bubble mailers",
    "pizza boxes 14in",
    "portion cups",
    "wooden cutlery",
    "paper straws",
    "bath tissue 2-ply",
    "mop heads",
    "degreaser",
]

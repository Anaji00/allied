"""Places a freight note to a forwarder may name: major world ports and cities, countries and provinces/states, plus the port codes (UN/LOCODE) and country codes we use. Anything not here is left out of a
forwarder note (the forwarder will ask). Add a name in ONE place: here. Lower case; a name of several words is stored whole."""

CITIES_AND_PORTS = """
shanghai ningbo shenzhen guangzhou qingdao tianjin xiamen dalian hong kong yantian busan seoul incheon tokyo yokohama osaka kobe nagoya taipei kaohsiung singapore port klang kuala lumpur penang bangkok laem chabang
ho chi minh city hanoi haiphong jakarta surabaya manila mumbai nhava sheva chennai kolkata mundra delhi karachi colombo dhaka chittagong dubai jebel ali abu dhabi doha jeddah dammam istanbul izmir mersin
rotterdam antwerp hamburg bremerhaven amsterdam felixstowe southampton london liverpool le havre marseille barcelona valencia algeciras genoa la spezia naples piraeus gdansk gdynia lisbon bilbao sines
durban cape town lagos mombasa tangier casablanca alexandria port said sydney melbourne brisbane fremantle auckland tauranga
vancouver prince rupert calgary edmonton winnipeg toronto montreal halifax ottawa windsor saskatoon regina quebec
los angeles long beach oakland seattle tacoma portland san francisco san diego houston galveston new orleans mobile savannah charleston norfolk baltimore philadelphia new york newark miami jacksonville tampa
boston chicago detroit cleveland cincinnati columbus indianapolis pittsburgh milwaukee minneapolis st louis kansas city omaha denver salt lake city phoenix las vegas dallas fort worth austin san antonio el paso
atlanta memphis nashville louisville charlotte laredo
manzanillo lazaro cardenas veracruz altamira monterrey guadalajara mexico city tijuana
santos buenos aires callao valparaiso cartagena panama colon balboa
""".split("\n")

REGIONS = """
united states usa america canada mexico china japan korea south india pakistan vietnam thailand malaysia indonesia philippines taiwan europe germany france spain italy netherlands belgium poland turkey uk united kingdom
england scotland wales ireland brazil argentina chile peru colombia australia new zealand south africa egypt morocco uae saudi arabia
alberta british columbia manitoba saskatchewan ontario quebec nova scotia new brunswick
alabama alaska arizona arkansas california colorado connecticut delaware florida georgia hawaii idaho illinois indiana iowa kansas kentucky louisiana maine maryland massachusetts michigan minnesota mississippi
missouri montana nebraska nevada new hampshire new jersey new mexico north carolina north dakota ohio oklahoma oregon pennsylvania rhode island south carolina south dakota tennessee texas utah vermont virginia
washington west wisconsin wyoming
north south east west central northern southern eastern western
""".split("\n")

CODES = """
usa can mex chn jpn kor ind vnm tha mys idn phl twn deu fra esp ita nld bel pol tur gbr aus nzl bra arg chl per col zaf egy mar are sau
uslax uslgb usoak ussea ustiw usnyc usewr usmia ussav uschs usnrk usbal ushou usmsy uschi usdet
cavan caprr camtr cahal cayyz cayyc
cnsha cnngb cnszx cngzg cntao cntxg cnxmn cndlc hkhkg krpus sgsin twkhh twtpe jptyo jpyok
nlrtm deham debrv beanr gbfxt gblgp frleh esvlc esbcn itgoa
aejea inbom inmaa inmun
mxzlo mxlzc mxver
""".split()


def _words(blocks):
    out = set()
    for block in blocks:
        for w in block.split():
            out.add(w)
    return out


PLACE_WORDS = _words(CITIES_AND_PORTS + REGIONS)
PLACE_CODES = set(CODES)


def is_place_word(word: str) -> bool:
    """One word of a place name, or a port or country code, from the list (any case)."""
    w = str(word or "").casefold()
    return w in PLACE_WORDS or w in PLACE_CODES

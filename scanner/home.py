"""General news of Israel that touches every stock of Tel Aviv: whether the exchange opens, what the Bank of Israel does in an emergency, the
country's credit rating, and its airport.

The papers that are read whole bring general news only when a rule knows it, and until the night of Jan 2 2027 the rules knew interest rates,
the export of chips, and war. With the market closed and a war begun, "the exchange will open on Monday as usual", "the Bank of Israel will
sell up to 30 billion dollars" or "Ben Gurion is shut" would have been passed by. In five weeks no headline on the country's rating was kept.
A rule only brings the headline in: what it weighs is for the reader to say, and nothing rings on a rule here.
"""
import re

_GERESH = "[׳'’`]?"
_WORD = lambda words: rf"(?<![א-ת])(?:{words})(?![א-ת])"
EXCHANGE = re.compile("|".join([
    _WORD("[ובהלמש]{0,2}בורסה") + ".*?" + _WORD("ו?(?:תיפתח|תפעל|תיסגר|תושבת|מושבתת|סגורה|תישאר|תקצר|תקוצר)") + "(?!.*(?:ב?עליות|ב?ירידות|ביציבות|באדום|בירוק))",
    _WORD("[ובהלמש]{0,2}מסחר") + " (?:ב?[א-ת]+ )?" + _WORD("יופסק|הופסק|יושבת|הושבת|יקוצר|יתקיים|לא יתקיים"),
    r"tel aviv (?:stock )?exchange.*?(?<![a-z])(?:to open|will open|opens? as|reopens?|clos\w+|shut|halt\w*|suspend\w*|trading hours)"]), re.I)
BANK = re.compile("|".join([
    _WORD("[ובהלמש]{0,2}בנק ישראל|[ולש]?הנגיד") + ".*?" + _WORD("ו?(?:ימכור|מוכר|מכר|ירכוש|יתערב|התערב|מתערב|דוחה|ידחה|דחה|הקדים|מקדים|יקדים)|נדחת[הו]?|חירום"),
    _WORD("[ובהלמש]{0,2}בנק ישראל|[ולש]?הנגיד") + ".*?" + _WORD("הותיר|השאיר|מותיר|משאיר|יותיר|ישאיר") + ".*?ריבית",
    r"bank of israel.*?(?<![a-z])(?:sells?|selling|interven\w+|emergency|postpon\w+|delay\w*|unscheduled|holds?|keeps?|leaves?)(?![a-z])"]), re.I)
RATING = re.compile("|".join([
    rf"(?:מודי{_GERESH}ס|פיץ{_GERESH}(?![א-ת])|S&P(?! ?500)|סוכנו?ת הדירוג|דירוג האשראי|תחזית הדירוג).*?" + _WORD("[ובלמש]{0,2}ישראל|[ובלמש]{0,2}המדינה"),
    _WORD("[ובלמש]{0,2}ישראל") + rf".*?(?:דירוג האשראי|הורדת דירוג|מודי{_GERESH}ס)",
    r"(?:moody['’]?s|fitch|s&p(?! ?500)).*?(?<!bank of )(?<![a-z])israel(?![a-z])|(?<![a-z])israel['’]?s? (?:\w+ )?(?:credit )?rating"]), re.I)
_PORT, _SHUT = "[ובהלמש]{0,2}נתב[״\"'׳]{0,2}ג", "[וש]?(?:נסגר|ייסגר|סגור|נפתח|ייפתח|הושבת|מושבת|בוטלו?|מבוטל(?:ות|ים)?|יבוטלו|פגע|נפגע|פגיעה|טילי?ם?|אזעק(?:ה|ות)|חוזר|מתחדש(?:ות|ים)?|יתחדשו|חידוש)"
AIRPORT = re.compile("|".join([
    _WORD(_PORT) + ".*?" + _WORD(_SHUT), _WORD(_SHUT) + ".*?" + _WORD(_PORT),
    r"ben[- ]gurion (?:international )?airport.*?(?<![a-z])(?:clos\w+|shut\w*|reopen\w*|halt\w*|suspend\w*|hit|struck|resum\w+|cancel\w*)"]), re.I)

RULES = [{"type": "macro", "label": label, "weight": 3, "kw": [], "is": lambda title, p=p: bool(p.search(title)), "effect": effect} for label, p, effect in (
    ("פעילות הבורסה בתל אביב", EXCHANGE, {}), ("בנק ישראל", BANK, {}), ("דירוג האשראי של ישראל", RATING, {}), ("נתב״ג", AIRPORT, {}))]

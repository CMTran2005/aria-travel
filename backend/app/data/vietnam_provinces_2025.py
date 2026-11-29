"""
Official 34 Provinces & Centrally-Governed Cities of Vietnam
according to National Assembly Resolution 202/2025/QH15 (2025 administrative merger).

Provides canonical province metadata, bounding boxes, merged-province lineage,
famous tourist sub-area aliases, and `resolve_province()` lookup helper.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Dict, List, Optional


def _strip_accents(text: str) -> str:
    if not text:
        return ""
    text = text.replace("đ", "d").replace("Đ", "D")
    nfkd = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


def normalize_place_text(text: str) -> str:
    """Lowercase, strip accents, remove admin prefixes and extra punctuation."""
    s = _strip_accents(text or "").lower().strip()
    s = re.sub(r"[\.\-_,;/()]+", " ", s)
    s = re.sub(r"^(tp|thanh pho|tinh)\s+", "", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


# Exact 34 provincial-level units (6 centrally-governed cities + 28 provinces)
VIETNAM_PROVINCES_2025: List[Dict[str, Any]] = [
    # ================= 6 THÀNH PHỐ TRỰC THUỘC TRUNG ƯƠNG =================
    {
        "code": "ha-noi",
        "name": "TP. Hà Nội",
        "short_name": "Hà Nội",
        "type": "city",
        "region": "Miền Bắc",
        "sub_region": "Đồng bằng sông Hồng",
        "center_lat": 21.0285,
        "center_lon": 105.8542,
        "bbox": [20.55, 105.28, 21.40, 106.05],
        "merged_from": ["TP. Hà Nội"],
        "description": "Thủ đô nghìn năm văn hiến, 36 phố phường, Hồ Gươm, Văn Miếu và ẩm thực tinh hoa.",
        "aliases": [
            "Hà Nội", "Ha Noi", "Hanoi", "Thủ đô", "Hoàn Kiếm", "Ba Đình",
            "Tây Hồ", "Phố cổ Hà Nội", "Ba Vì", "Sơn Tây", "Bát Tràng", "Chùa Hương"
        ],
        "sub_areas": {
            "hoan kiem": "Hoàn Kiếm",
            "pho co": "Hoàn Kiếm",
            "pho co ha noi": "Hoàn Kiếm",
            "ba dinh": "Ba Đình",
            "tay ho": "Tây Hồ",
            "ba vi": "Ba Vì",
            "bat trang": "Gia Lâm",
            "son tay": "Sơn Tây",
            "chua huong": "Mỹ Đức",
        },
    },
    {
        "code": "hue",
        "name": "TP. Huế",
        "short_name": "Huế",
        "type": "city",
        "region": "Miền Trung",
        "sub_region": "Bắc Trung Bộ",
        "center_lat": 16.4637,
        "center_lon": 107.5909,
        "bbox": [15.98, 107.00, 16.75, 108.22],
        "merged_from": ["Thừa Thiên Huế"],
        "description": "Cố đô di sản UNESCO với Đại Nội, hệ thống lăng tẩm triều Nguyễn, sông Hương và ẩm thực cung đình.",
        "aliases": [
            "Huế", "Hue", "Thừa Thiên Huế", "Thua Thien Hue", "Cố đô Huế",
            "Lăng Cô", "Bạch Mã", "Phá Tam Giang", "Thuận An", "A Lưới"
        ],
        "sub_areas": {
            "lang co": "Lăng Cô",
            "bach ma": "Bạch Mã",
            "pha tam giang": "Phá Tam Giang",
            "thuan an": "Thuận An",
        },
    },
    {
        "code": "hai-phong",
        "name": "TP. Hải Phòng",
        "short_name": "Hải Phòng",
        "type": "city",
        "region": "Miền Bắc",
        "sub_region": "Đồng bằng sông Hồng",
        "center_lat": 20.8449,
        "center_lon": 106.6881,
        "bbox": [20.55, 106.10, 21.25, 107.18],
        "merged_from": ["TP. Hải Phòng", "Hải Dương"],
        "description": "Thành phố cảng hoa phượng đỏ, đảo Cát Bà, vịnh Lan Hạ cùng di sản Côn Sơn - Kiếp Bạc (Hải Dương).",
        "aliases": [
            "Hải Phòng", "Hai Phong", "Hải Dương", "Hai Duong", "Cát Bà", "Cat Ba",
            "Vịnh Lan Hạ", "Đồ Sơn", "Côn Sơn", "Kiếp Bạc", "Chí Linh", "Đảo Cò"
        ],
        "sub_areas": {
            "hai duong": "Hải Dương",
            "cat ba": "Cát Bà",
            "vinh lan ha": "Cát Bà",
            "do son": "Đồ Sơn",
            "con son": "Chí Linh",
            "kiep bac": "Chí Linh",
            "chi linh": "Chí Linh",
        },
    },
    {
        "code": "da-nang",
        "name": "TP. Đà Nẵng",
        "short_name": "Đà Nẵng",
        "type": "city",
        "region": "Miền Trung",
        "sub_region": "Duyên hải Nam Trung Bộ",
        "center_lat": 16.0544,
        "center_lon": 108.2022,
        "bbox": [14.95, 107.22, 16.22, 108.78],
        "merged_from": ["TP. Đà Nẵng", "Quảng Nam"],
        "description": "Thành phố biển năng động kết nối trọn vẹn Phố cổ Hội An, Thánh địa Mỹ Sơn, Bà Nà Hills và Cù Lao Chàm.",
        "aliases": [
            "Đà Nẵng", "Da Nang", "Danang", "Quảng Nam", "Quang Nam",
            "Hội An", "Hoi An", "Bà Nà", "Ba Na", "Bà Nà Hills", "Mỹ Sơn",
            "Cù Lao Chàm", "Sơn Trà", "Ngũ Hành Sơn", "Tam Kỳ", "Mỹ Khê"
        ],
        "sub_areas": {
            "hoi an": "Hội An",
            "pho co hoi an": "Hội An",
            "cu lao cham": "Hội An",
            "my son": "Duy Xuyên",
            "quang nam": "Hội An",
            "tam ky": "Tam Kỳ",
            "ba na": "Hòa Vang",
            "ba na hills": "Hòa Vang",
            "son tra": "Sơn Trà",
            "my khe": "Sơn Trà",
            "ngu hanh son": "Ngũ Hành Sơn",
        },
    },
    {
        "code": "ho-chi-minh",
        "name": "TP. Hồ Chí Minh",
        "short_name": "TP. Hồ Chí Minh",
        "type": "city",
        "region": "Miền Nam",
        "sub_region": "Đông Nam Bộ",
        "center_lat": 10.7769,
        "center_lon": 106.7009,
        "bbox": [8.60, 106.28, 11.52, 107.65],
        "merged_from": ["TP. Hồ Chí Minh", "Bình Dương", "Bà Rịa - Vũng Tàu"],
        "description": "Siêu đô thị sôi động nhất Việt Nam, kết hợp biển Vũng Tàu, Hồ Tràm, đảo Côn Đảo và làng nghề Bình Dương.",
        "aliases": [
            "Hồ Chí Minh", "Ho Chi Minh", "TP HCM", "TPHCM", "HCM", "HCMC",
            "Sài Gòn", "Sai Gon", "Saigon", "Bình Dương", "Binh Duong",
            "Bà Rịa - Vũng Tàu", "Ba Ria Vung Tau", "Bà Rịa", "Vũng Tàu", "Vung Tau",
            "Côn Đảo", "Con Dao", "Hồ Tràm", "Củ Chi", "Cần Giờ", "Thủ Dầu Một"
        ],
        "sub_areas": {
            "vung tau": "Vũng Tàu",
            "ba ria": "Vũng Tàu",
            "ba ria vung tau": "Vũng Tàu",
            "ho tram": "Hồ Tràm",
            "con dao": "Côn Đảo",
            "binh duong": "Bình Dương",
            "thu dau mot": "Bình Dương",
            "cu chi": "Củ Chi",
            "can gio": "Cần Giờ",
            "sai gon": "Trung tâm Sài Gòn",
            "saigon": "Trung tâm Sài Gòn",
        },
    },
    {
        "code": "can-tho",
        "name": "TP. Cần Thơ",
        "short_name": "Cần Thơ",
        "type": "city",
        "region": "Miền Nam",
        "sub_region": "Đồng bằng sông Cửu Long",
        "center_lat": 10.0452,
        "center_lon": 105.7469,
        "bbox": [9.20, 105.22, 10.32, 106.30],
        "merged_from": ["TP. Cần Thơ", "Sóc Trăng", "Hậu Giang"],
        "description": "Thủ phủ miền Tây sông nước với chợ nổi Cái Răng, chùa Khmer Sóc Trăng và rừng tràm Lung Ngọc Hoàng (Hậu Giang).",
        "aliases": [
            "Cần Thơ", "Can Tho", "Tây Đô", "Cái Răng", "Ninh Kiều",
            "Sóc Trăng", "Soc Trang", "Hậu Giang", "Hau Giang", "Vị Thanh", "Ngã Bảy", "Chùa Dơi"
        ],
        "sub_areas": {
            "soc trang": "Sóc Trăng",
            "hau giang": "Hậu Giang",
            "vi thanh": "Hậu Giang",
            "cai rang": "Ninh Kiều - Cái Răng",
            "ninh kieu": "Ninh Kiều - Cái Răng",
        },
    },

    # ================= 28 TỈNH =================
    {
        "code": "cao-bang",
        "name": "Cao Bằng",
        "short_name": "Cao Bằng",
        "type": "province",
        "region": "Miền Bắc",
        "sub_region": "Đông Bắc",
        "center_lat": 22.6657,
        "center_lon": 106.2579,
        "bbox": [22.35, 105.25, 23.12, 106.86],
        "merged_from": ["Cao Bằng"],
        "description": "Công viên địa chất toàn cầu Non Nước Cao Bằng, thác Bản Giốc hùng vĩ, hang Pác Bó và núi Mắt Thần.",
        "aliases": ["Cao Bằng", "Cao Bang", "Bản Giốc", "Ban Gioc", "Pác Bó", "Trùng Khánh", "Động Ngườm Ngao"],
        "sub_areas": {
            "ban gioc": "Trùng Khánh",
            "trung khanh": "Trùng Khánh",
            "pac bo": "Hà Quảng",
        },
    },
    {
        "code": "dien-bien",
        "name": "Điện Biên",
        "short_name": "Điện Biên",
        "type": "province",
        "region": "Miền Bắc",
        "sub_region": "Tây Bắc",
        "center_lat": 21.3860,
        "center_lon": 103.0230,
        "bbox": [20.90, 102.10, 22.55, 103.60],
        "merged_from": ["Điện Biên"],
        "description": "Vùng đất lịch sử Điện Biên Phủ hào hùng, thung lũng Mường Thanh, đèo Pha Đin và cực Tây A Pa Chải.",
        "aliases": ["Điện Biên", "Dien Bien", "Điện Biên Phủ", "Mường Thanh", "A Pa Chải", "Pha Đin", "Mường Phăng"],
        "sub_areas": {
            "dien bien phu": "Điện Biên Phủ",
            "muong phang": "Mường Phăng",
            "a pa chai": "Mường Nhé",
        },
    },
    {
        "code": "lai-chau",
        "name": "Lai Châu",
        "short_name": "Lai Châu",
        "type": "province",
        "region": "Miền Bắc",
        "sub_region": "Tây Bắc",
        "center_lat": 22.3864,
        "center_lon": 103.4703,
        "bbox": [21.68, 102.32, 22.82, 103.98],
        "merged_from": ["Lai Châu"],
        "description": "Thiên đường săn mây Tây Bắc với đèo Ô Quy Hồ, cầu kính Rồng Mây, cao nguyên Sìn Hồ và bản Sin Suối Hồ.",
        "aliases": ["Lai Châu", "Lai Chau", "Sìn Hồ", "Sin Ho", "Ô Quy Hồ", "Tam Đường", "Sin Suối Hồ", "Pu Ta Leng"],
        "sub_areas": {
            "sin ho": "Sìn Hồ",
            "o quy ho": "Tam Đường",
            "tam duong": "Tam Đường",
            "sin suoi ho": "Phong Thổ",
        },
    },
    {
        "code": "lang-son",
        "name": "Lạng Sơn",
        "short_name": "Lạng Sơn",
        "type": "province",
        "region": "Miền Bắc",
        "sub_region": "Đông Bắc",
        "center_lat": 21.8537,
        "center_lon": 106.7615,
        "bbox": [21.30, 106.08, 22.46, 107.38],
        "merged_from": ["Lạng Sơn"],
        "description": "Xứ Lạng biên cương với đỉnh Mẫu Sơn, động Tam Thanh, thung lũng Bắc Sơn, Ải Chi Lăng và vịt quay lá mắc mật.",
        "aliases": ["Lạng Sơn", "Lang Son", "Mẫu Sơn", "Mau Son", "Bắc Sơn", "Hữu Lũng", "Tam Thanh", "Đồng Đăng"],
        "sub_areas": {
            "mau son": "Mẫu Sơn",
            "bac son": "Bắc Sơn",
            "huu lung": "Hữu Lũng",
        },
    },
    {
        "code": "son-la",
        "name": "Sơn La",
        "short_name": "Sơn La",
        "type": "province",
        "region": "Miền Bắc",
        "sub_region": "Tây Bắc",
        "center_lat": 21.3256,
        "center_lon": 103.9188,
        "bbox": [20.65, 103.18, 22.05, 105.05],
        "merged_from": ["Sơn La"],
        "description": "Cao nguyên Mộc Châu xanh mướt đồi chè, thiên đường mây Tà Xùa, nhà tù Sơn La và lòng hồ sông Đà.",
        "aliases": ["Sơn La", "Son La", "Mộc Châu", "Moc Chau", "Tà Xùa", "Ta Xua", "Bắc Yên", "Quỳnh Nhai", "Ngọc Chiến"],
        "sub_areas": {
            "moc chau": "Mộc Châu",
            "ta xua": "Tà Xùa",
            "bac yen": "Tà Xùa",
            "quynh nhai": "Quỳnh Nhai",
        },
    },
    {
        "code": "quang-ninh",
        "name": "Quảng Ninh",
        "short_name": "Quảng Ninh",
        "type": "province",
        "region": "Miền Bắc",
        "sub_region": "Đông Bắc",
        "center_lat": 20.9599,
        "center_lon": 107.0425,
        "bbox": [20.65, 106.42, 21.68, 108.12],
        "merged_from": ["Quảng Ninh"],
        "description": "Di sản thiên nhiên thế giới Vịnh Hạ Long, danh thắng Yên Tử, đảo Cô Tô, Quan Lạn và sống lưng khủng long Bình Liêu.",
        "aliases": [
            "Quảng Ninh", "Quang Ninh", "Hạ Long", "Ha Long", "Halong",
            "Vịnh Hạ Long", "Yên Tử", "Cô Tô", "Quan Lạn", "Vân Đồn", "Bình Liêu", "Móng Cái", "Bãi Cháy"
        ],
        "sub_areas": {
            "ha long": "Hạ Long",
            "halong": "Hạ Long",
            "vinh ha long": "Hạ Long",
            "bai chay": "Hạ Long",
            "yen tu": "Uông Bí - Yên Tử",
            "co to": "Cô Tô - Vân Đồn",
            "van don": "Cô Tô - Vân Đồn",
            "binh lieu": "Bình Liêu",
            "mong cai": "Móng Cái",
        },
    },
    {
        "code": "thanh-hoa",
        "name": "Thanh Hóa",
        "short_name": "Thanh Hóa",
        "type": "province",
        "region": "Miền Trung",
        "sub_region": "Bắc Trung Bộ",
        "center_lat": 19.8067,
        "center_lon": 105.7852,
        "bbox": [19.28, 104.35, 20.68, 106.10],
        "merged_from": ["Thanh Hóa"],
        "description": "Xứ Thanh địa linh nhân kiệt với biển Sầm Sơn, khu bảo tồn Pù Luông, Thành Nhà Hồ di sản UNESCO và suối cá thần.",
        "aliases": [
            "Thanh Hóa", "Thanh Hoa", "Sầm Sơn", "Sam Son", "Pù Luông", "Pu Luong",
            "Thành Nhà Hồ", "Lam Kinh", "Hải Tiến", "Bến En"
        ],
        "sub_areas": {
            "sam son": "Sầm Sơn",
            "pu luong": "Pù Luông",
            "thanh nha ho": "Vĩnh Lộc",
            "lam kinh": "Thọ Xuân",
        },
    },
    {
        "code": "nghe-an",
        "name": "Nghệ An",
        "short_name": "Nghệ An",
        "type": "province",
        "region": "Miền Trung",
        "sub_region": "Bắc Trung Bộ",
        "center_lat": 18.6796,
        "center_lon": 105.6813,
        "bbox": [18.52, 103.85, 20.02, 105.85],
        "merged_from": ["Nghệ An"],
        "description": "Quê hương Chủ tịch Hồ Chí Minh (Làng Sen - Kim Liên), biển Cửa Lò, VQG Pù Mát và đồi chè Thanh Chương.",
        "aliases": [
            "Nghệ An", "Nghe An", "Vinh", "TP Vinh", "Cửa Lò", "Cua Lo",
            "Kim Liên", "Làng Sen", "Pù Mát", "Con Cuông", "Thanh Chương"
        ],
        "sub_areas": {
            "vinh": "Vinh",
            "cua lo": "Cửa Lò",
            "kim lien": "Nam Đàn",
            "lang sen": "Nam Đàn",
            "pu mat": "Con Cuông",
        },
    },
    {
        "code": "ha-tinh",
        "name": "Hà Tĩnh",
        "short_name": "Hà Tĩnh",
        "type": "province",
        "region": "Miền Trung",
        "sub_region": "Bắc Trung Bộ",
        "center_lat": 18.3559,
        "center_lon": 105.8877,
        "bbox": [17.90, 105.10, 18.78, 106.52],
        "merged_from": ["Hà Tĩnh"],
        "description": "Đất học Hồng Lam với bãi biển Thiên Cầm, chùa Hương Tích, Ngã ba Đồng Lộc, hồ Kẻ Gỗ và Khu lưu niệm Nguyễn Du.",
        "aliases": [
            "Hà Tĩnh", "Ha Tinh", "Thiên Cầm", "Thien Cam", "Hương Tích",
            "Ngã ba Đồng Lộc", "Hồ Kẻ Gỗ", "Kỳ Anh", "Nghi Xuân"
        ],
        "sub_areas": {
            "thien cam": "Thiên Cầm",
            "huong tich": "Can Lộc",
            "dong loc": "Can Lộc",
        },
    },
    {
        "code": "tuyen-quang",
        "name": "Tuyên Quang",
        "short_name": "Tuyên Quang",
        "type": "province",
        "region": "Miền Bắc",
        "sub_region": "Đông Bắc",
        "center_lat": 22.1500,
        "center_lon": 105.1000,
        "bbox": [21.50, 104.35, 23.40, 105.62],
        "merged_from": ["Tuyên Quang", "Hà Giang"],
        "description": "Kết nối Cao nguyên đá Đồng Văn, đèo Mã Pí Lèng, cột cờ Lũng Cú (Hà Giang) với hồ Na Hang và khu di tích Tân Trào.",
        "aliases": [
            "Tuyên Quang", "Tuyen Quang", "Hà Giang", "Ha Giang", "Đồng Văn", "Dong Van",
            "Mã Pí Lèng", "Lũng Cú", "Mèo Vạc", "Hoàng Su Phì", "Na Hang", "Tân Trào", "Lâm Bình"
        ],
        "sub_areas": {
            "ha giang": "Hà Giang",
            "dong van": "Đồng Văn",
            "ma pi leng": "Đồng Văn",
            "meo vac": "Mèo Vạc",
            "lung cu": "Đồng Văn",
            "hoang su phi": "Hoàng Su Phì",
            "na hang": "Na Hang",
            "tan trao": "Sơn Dương",
        },
    },
    {
        "code": "lao-cai",
        "name": "Lào Cai",
        "short_name": "Lào Cai",
        "type": "province",
        "region": "Miền Bắc",
        "sub_region": "Tây Bắc",
        "center_lat": 22.3380,
        "center_lon": 103.8448,
        "bbox": [21.30, 103.52, 22.85, 105.15],
        "merged_from": ["Lào Cai", "Yên Bái"],
        "description": "Thủ phủ du lịch Tây Bắc với Sa Pa, đỉnh Fansipan, Y Tý, Bắc Hà và ruộng bậc thang Mù Cang Chải, hồ Thác Bà (Yên Bái).",
        "aliases": [
            "Lào Cai", "Lao Cai", "Sa Pa", "Sapa", "Fansipan", "Yên Bái", "Yen Bai",
            "Mù Cang Chải", "Mu Cang Chai", "Bắc Hà", "Y Tý", "Hồ Thác Bà", "Trạm Tấu", "Suối Giàng"
        ],
        "sub_areas": {
            "sa pa": "Sa Pa",
            "sapa": "Sa Pa",
            "fansipan": "Sa Pa",
            "yen bai": "Yên Bái",
            "mu cang chai": "Mù Cang Chải",
            "bac ha": "Bắc Hà",
            "y ty": "Bát Xát",
            "tram tau": "Trạm Tấu",
        },
    },
    {
        "code": "thai-nguyen",
        "name": "Thái Nguyên",
        "short_name": "Thái Nguyên",
        "type": "province",
        "region": "Miền Bắc",
        "sub_region": "Đông Bắc",
        "center_lat": 21.5942,
        "center_lon": 105.8482,
        "bbox": [21.30, 105.45, 22.75, 106.28],
        "merged_from": ["Thái Nguyên", "Bắc Kạn"],
        "description": "Đệ nhất danh trà Tân Cương, hồ Núi Cốc kết hợp Vườn quốc gia và hồ Ba Bể kỳ vĩ (Bắc Kạn).",
        "aliases": [
            "Thái Nguyên", "Thai Nguyen", "Bắc Kạn", "Bac Kan", "Hồ Ba Bể", "Ba Be",
            "Hồ Núi Cốc", "Tân Cương", "ATK Định Hóa", "Động Puông"
        ],
        "sub_areas": {
            "bac kan": "Ba Bể - Bắc Kạn",
            "ba be": "Ba Bể - Bắc Kạn",
            "ho ba be": "Ba Bể - Bắc Kạn",
            "tan cuong": "Thái Nguyên",
            "ho nui coc": "Thái Nguyên",
        },
    },
    {
        "code": "phu-tho",
        "name": "Phú Thọ",
        "short_name": "Phú Thọ",
        "type": "province",
        "region": "Miền Bắc",
        "sub_region": "Trung du Bắc Bộ",
        "center_lat": 21.3227,
        "center_lon": 105.4020,
        "bbox": [20.32, 104.80, 21.75, 105.85],
        "merged_from": ["Phú Thọ", "Vĩnh Phúc", "Hòa Bình"],
        "description": "Đất Tổ Đền Hùng, đồi chè Long Cốc hòa quyện cùng Tam Đảo, Tây Thiên (Vĩnh Phúc) và Mai Châu, Thung Nai (Hòa Bình).",
        "aliases": [
            "Phú Thọ", "Phu Tho", "Việt Trì", "Đền Hùng", "Vĩnh Phúc", "Vinh Phuc",
            "Tam Đảo", "Tam Dao", "Đại Lải", "Tây Thiên", "Hòa Bình", "Hoa Binh",
            "Mai Châu", "Mai Chau", "Thung Nai", "Kim Bôi", "Long Cốc"
        ],
        "sub_areas": {
            "viet tri": "Việt Trì - Đền Hùng",
            "den hung": "Việt Trì - Đền Hùng",
            "vinh phuc": "Tam Đảo - Vĩnh Phúc",
            "tam dao": "Tam Đảo - Vĩnh Phúc",
            "dai lai": "Tam Đảo - Vĩnh Phúc",
            "hoa binh": "Hòa Bình",
            "mai chau": "Mai Châu",
            "thung nai": "Hòa Bình",
            "kim boi": "Hòa Bình",
        },
    },
    {
        "code": "bac-ninh",
        "name": "Bắc Ninh",
        "short_name": "Bắc Ninh",
        "type": "province",
        "region": "Miền Bắc",
        "sub_region": "Đồng bằng sông Hồng",
        "center_lat": 21.1861,
        "center_lon": 106.0763,
        "bbox": [20.95, 105.88, 21.65, 107.02],
        "merged_from": ["Bắc Ninh", "Bắc Giang"],
        "description": "Miền Quan họ Kinh Bắc với chùa Dâu, chùa Bút Tháp, tranh Đông Hồ kết nối Tây Yên Tử và chùa Vĩnh Nghiêm (Bắc Giang).",
        "aliases": [
            "Bắc Ninh", "Bac Ninh", "Bắc Giang", "Bac Giang", "Kinh Bắc",
            "Đông Hồ", "Chùa Dâu", "Tây Yên Tử", "Chùa Vĩnh Nghiêm", "Hồ Khuôn Thần", "Lục Ngạn"
        ],
        "sub_areas": {
            "bac giang": "Bắc Giang",
            "tay yen tu": "Tây Yên Tử",
            "kinh bac": "Bắc Ninh",
        },
    },
    {
        "code": "hung-yen",
        "name": "Hưng Yên",
        "short_name": "Hưng Yên",
        "type": "province",
        "region": "Miền Bắc",
        "sub_region": "Đồng bằng sông Hồng",
        "center_lat": 20.6464,
        "center_lon": 106.0511,
        "bbox": [20.28, 105.88, 21.02, 106.68],
        "merged_from": ["Hưng Yên", "Thái Bình"],
        "description": "Thứ nhất Kinh Kỳ, thứ nhì Phố Hiến, làng Nôm cổ kính kết nối chùa Keo, biển Vô Cực và Cồn Vành (Thái Bình).",
        "aliases": [
            "Hưng Yên", "Hung Yen", "Phố Hiến", "Ecopark", "Làng Nôm",
            "Thái Bình", "Thai Binh", "Chùa Keo", "Biển Vô Cực", "Cồn Vành", "Đồng Châu"
        ],
        "sub_areas": {
            "thai binh": "Thái Bình",
            "chua keo": "Thái Bình",
            "con vanh": "Thái Bình",
            "pho hien": "Phố Hiến - Hưng Yên",
        },
    },
    {
        "code": "ninh-binh",
        "name": "Ninh Bình",
        "short_name": "Ninh Bình",
        "type": "province",
        "region": "Miền Bắc",
        "sub_region": "Đồng bằng sông Hồng",
        "center_lat": 20.2506,
        "center_lon": 105.9745,
        "bbox": [19.90, 105.52, 20.68, 106.58],
        "merged_from": ["Ninh Bình", "Hà Nam", "Nam Định"],
        "description": "Quần thể di sản Tràng An, Tam Cốc, Hang Múa, Bái Đính kết nối chùa Tam Chúc (Hà Nam) và Đền Trần, VQG Xuân Thủy (Nam Định).",
        "aliases": [
            "Ninh Bình", "Ninh Binh", "Tràng An", "Tam Cốc", "Hang Múa", "Bái Đính", "Cúc Phương",
            "Hà Nam", "Ha Nam", "Tam Chúc", "Phủ Lý", "Nam Định", "Nam Dinh", "Đền Trần", "Phủ Dầy", "Xuân Thủy"
        ],
        "sub_areas": {
            "trang an": "Tràng An - Hoa Lư",
            "tam coc": "Tràng An - Hoa Lư",
            "ha nam": "Hà Nam",
            "tam chuc": "Hà Nam",
            "nam dinh": "Nam Định",
            "xuan thuy": "Nam Định",
        },
    },
    {
        "code": "quang-tri",
        "name": "Quảng Trị",
        "short_name": "Quảng Trị",
        "type": "province",
        "region": "Miền Trung",
        "sub_region": "Bắc Trung Bộ",
        "center_lat": 17.4689,
        "center_lon": 106.6223,
        "bbox": [16.30, 105.60, 18.08, 107.42],
        "merged_from": ["Quảng Trị", "Quảng Bình"],
        "description": "Vương quốc hang động Phong Nha - Kẻ Bàng, biển Nhật Lệ (Quảng Bình) nối liền Thành cổ Quảng Trị, địa đạo Vịnh Mốc và đảo Cồn Cỏ.",
        "aliases": [
            "Quảng Trị", "Quang Tri", "Quảng Bình", "Quang Binh", "Phong Nha", "Phong Nha Kẻ Bàng",
            "Đồng Hới", "Dong Hoi", "Nhật Lệ", "Động Thiên Đường", "Vịnh Mốc", "Đông Hà", "Cồn Cỏ", "Khe Sanh"
        ],
        "sub_areas": {
            "quang binh": "Đồng Hới - Quảng Bình",
            "dong hoi": "Đồng Hới - Quảng Bình",
            "phong nha": "Phong Nha - Kẻ Bàng",
            "dong ha": "Đông Hà - Quảng Trị",
            "khe sanh": "Hướng Hóa",
        },
    },
    {
        "code": "quang-ngai",
        "name": "Quảng Ngãi",
        "short_name": "Quảng Ngãi",
        "type": "province",
        "region": "Miền Trung",
        "sub_region": "Duyên hải Nam Trung Bộ & Tây Nguyên",
        "center_lat": 15.1214,
        "center_lon": 108.8044,
        "bbox": [14.00, 107.32, 15.45, 109.20],
        "merged_from": ["Quảng Ngãi", "Kon Tum"],
        "description": "Đảo núi lửa Lý Sơn, biển Mỹ Khê kết nối cao nguyên mát lành Măng Đen, Nhà thờ gỗ và cầu treo Kon Klor (Kon Tum).",
        "aliases": [
            "Quảng Ngãi", "Quang Ngai", "Lý Sơn", "Ly Son", "Kon Tum", "Kontum",
            "Măng Đen", "Mang Den", "Kon Klor", "Ngã ba Đông Dương", "Sa Huỳnh"
        ],
        "sub_areas": {
            "ly son": "Đảo Lý Sơn",
            "kon tum": "Kon Tum",
            "mang den": "Măng Đen",
        },
    },
    {
        "code": "gia-lai",
        "name": "Gia Lai",
        "short_name": "Gia Lai",
        "type": "province",
        "region": "Miền Trung",
        "sub_region": "Tây Nguyên & Duyên hải Nam Trung Bộ",
        "center_lat": 13.9833,
        "center_lon": 108.0000,
        "bbox": [12.98, 107.30, 14.75, 109.38],
        "merged_from": ["Gia Lai", "Bình Định"],
        "description": "Biển Hồ T'nưng, núi lửa Chư Đăng Ya, Pleiku kết nối thiên đường biển Kỳ Co, Eo Gió, Ghềnh Ráng và tháp Chăm Quy Nhơn (Bình Định).",
        "aliases": [
            "Gia Lai", "Pleiku", "Chư Đăng Ya", "Biển Hồ", "Bình Định", "Binh Dinh",
            "Quy Nhơn", "Quy Nhon", "Kỳ Co", "Eo Gió", "Tây Sơn", "Cù Lao Xanh"
        ],
        "sub_areas": {
            "pleiku": "Pleiku",
            "quy nhon": "Quy Nhơn",
            "binh dinh": "Quy Nhơn",
            "ky co": "Quy Nhơn",
            "eo gio": "Quy Nhơn",
        },
    },
    {
        "code": "dak-lak",
        "name": "Đắk Lắk",
        "short_name": "Đắk Lắk",
        "type": "province",
        "region": "Miền Trung",
        "sub_region": "Tây Nguyên & Duyên hải Nam Trung Bộ",
        "center_lat": 12.6667,
        "center_lon": 108.0500,
        "bbox": [12.15, 107.45, 13.70, 109.50],
        "merged_from": ["Đắk Lắk", "Phú Yên"],
        "description": "Thủ phủ cà phê Buôn Ma Thuột, thác Dray Nur, hồ Lắk nối liền xứ hoa vàng cỏ xanh Ghềnh Đá Đĩa, Mũi Điện, Tuy Hòa (Phú Yên).",
        "aliases": [
            "Đắk Lắk", "Dak Lak", "Buôn Ma Thuột", "Buon Ma Thuot", "BMT", "Buôn Đôn", "Hồ Lắk",
            "Phú Yên", "Phu Yen", "Tuy Hòa", "Tuy Hoa", "Ghềnh Đá Đĩa", "Mũi Điện", "Bãi Xép"
        ],
        "sub_areas": {
            "buon ma thuot": "Buôn Ma Thuột",
            "bmt": "Buôn Ma Thuột",
            "phu yen": "Tuy Hòa - Phú Yên",
            "tuy hoa": "Tuy Hòa - Phú Yên",
            "ghenh da dia": "Tuy Hòa - Phú Yên",
        },
    },
    {
        "code": "khanh-hoa",
        "name": "Khánh Hòa",
        "short_name": "Khánh Hòa",
        "type": "province",
        "region": "Miền Trung",
        "sub_region": "Duyên hải Nam Trung Bộ",
        "center_lat": 12.2388,
        "center_lon": 109.1967,
        "bbox": [11.28, 108.60, 12.92, 109.50],
        "merged_from": ["Khánh Hòa", "Ninh Thuận"],
        "description": "Vịnh biển Nha Trang, VinWonders, Tháp Bà Ponagar kết nối vịnh Vĩnh Hy, Hang Rái, đồi cát Nam Cương và tháp Chăm Phan Rang (Ninh Thuận).",
        "aliases": [
            "Khánh Hòa", "Khanh Hoa", "Nha Trang", "Cam Ranh", "Bình Ba", "Điệp Sơn",
            "Ninh Thuận", "Ninh Thuan", "Phan Rang", "Vĩnh Hy", "Vinh Hy", "Hang Rái", "Mũi Dinh"
        ],
        "sub_areas": {
            "nha trang": "Nha Trang",
            "cam ranh": "Cam Ranh",
            "ninh thuan": "Phan Rang - Vĩnh Hy",
            "phan rang": "Phan Rang - Vĩnh Hy",
            "vinh hy": "Phan Rang - Vĩnh Hy",
            "hang rai": "Phan Rang - Vĩnh Hy",
        },
    },
    {
        "code": "lam-dong",
        "name": "Lâm Đồng",
        "short_name": "Lâm Đồng",
        "type": "province",
        "region": "Miền Trung",
        "sub_region": "Tây Nguyên & Nam Trung Bộ",
        "center_lat": 11.9404,
        "center_lon": 108.4583,
        "bbox": [10.48, 107.20, 12.82, 109.05],
        "merged_from": ["Lâm Đồng", "Bình Thuận", "Đắk Nông"],
        "description": "Thành phố ngàn hoa Đà Lạt, đồi chè Bảo Lộc kết nối thiên đường resort biển Mũi Né - Phan Thiết, đảo Phú Quý (Bình Thuận) và hồ Tà Đùng (Đắk Nông).",
        "aliases": [
            "Lâm Đồng", "Lam Dong", "Đà Lạt", "Da Lat", "Dalat", "Bảo Lộc", "Langbiang",
            "Bình Thuận", "Binh Thuan", "Phan Thiết", "Phan Thiet", "Mũi Né", "Mui Ne",
            "Phú Quý", "Đắk Nông", "Dak Nong", "Tà Đùng", "Ta Dung", "Gia Nghĩa"
        ],
        "sub_areas": {
            "da lat": "Đà Lạt",
            "dalat": "Đà Lạt",
            "bao loc": "Bảo Lộc",
            "mui ne": "Mũi Né - Phan Thiết",
            "phan thiet": "Mũi Né - Phan Thiết",
            "binh thuan": "Mũi Né - Phan Thiết",
            "phu quy": "Mũi Né - Phan Thiết",
            "dak nong": "Tà Đùng - Đắk Nông",
            "ta dung": "Tà Đùng - Đắk Nông",
            "gia nghia": "Tà Đùng - Đắk Nông",
        },
    },
    {
        "code": "dong-nai",
        "name": "Đồng Nai",
        "short_name": "Đồng Nai",
        "type": "province",
        "region": "Miền Nam",
        "sub_region": "Đông Nam Bộ",
        "center_lat": 10.9574,
        "center_lon": 106.8427,
        "bbox": [10.55, 106.45, 12.35, 107.65],
        "merged_from": ["Đồng Nai", "Bình Phước"],
        "description": "Vườn quốc gia Cát Tiên, hồ Trị An, núi Chứa Chan kết nối VQG Bù Gia Mập, núi Bà Rá và sóc Bom Bo (Bình Phước).",
        "aliases": [
            "Đồng Nai", "Dong Nai", "Biên Hòa", "Bien Hoa", "Cát Tiên", "Nam Cát Tiên", "Hồ Trị An",
            "Bình Phước", "Binh Phuoc", "Đồng Xoài", "Bù Gia Mập", "Núi Bà Rá", "Trảng Bom"
        ],
        "sub_areas": {
            "bien hoa": "Biên Hòa",
            "cat tien": "Cát Tiên",
            "binh phuoc": "Bình Phước",
            "dong xoai": "Bình Phước",
            "bu gia map": "Bình Phước",
        },
    },
    {
        "code": "tay-ninh",
        "name": "Tây Ninh",
        "short_name": "Tây Ninh",
        "type": "province",
        "region": "Miền Nam",
        "sub_region": "Đông Nam Bộ & ĐBSCL",
        "center_lat": 11.3100,
        "center_lon": 106.0983,
        "bbox": [10.35, 105.50, 11.82, 106.78],
        "merged_from": ["Tây Ninh", "Long An"],
        "description": "Nóc nhà Nam Bộ Núi Bà Đen, Tòa thánh Cao Đài, hồ Dầu Tiếng nối liền làng nổi Tân Lập và vườn thú Mỹ Quỳnh (Long An).",
        "aliases": [
            "Tây Ninh", "Tay Ninh", "Núi Bà Đen", "Tòa Thánh Cao Đài", "Hồ Dầu Tiếng",
            "Long An", "Tân An", "Làng nổi Tân Lập", "Đồng Tháp Mười"
        ],
        "sub_areas": {
            "nui ba den": "Tây Ninh",
            "long an": "Long An",
            "tan an": "Long An",
            "tan lap": "Long An",
        },
    },
    {
        "code": "dong-thap",
        "name": "Đồng Tháp",
        "short_name": "Đồng Tháp",
        "type": "province",
        "region": "Miền Nam",
        "sub_region": "Đồng bằng sông Cửu Long",
        "center_lat": 10.4938,
        "center_lon": 105.6882,
        "bbox": [10.18, 105.18, 10.98, 106.82],
        "merged_from": ["Đồng Tháp", "Tiền Giang"],
        "description": "Đất Sen Hồng với làng hoa Sa Đéc, VQG Tràm Chim, Xẻo Quýt kết nối cù lao Thới Sơn, chùa Vĩnh Tràng và chợ nổi Cái Bè (Tiền Giang).",
        "aliases": [
            "Đồng Tháp", "Dong Thap", "Sa Đéc", "Sa Dec", "Cao Lãnh", "Tràm Chim", "Xẻo Quýt",
            "Tiền Giang", "Tien Giang", "Mỹ Tho", "My Tho", "Cái Bè", "Thới Sơn", "Gò Công"
        ],
        "sub_areas": {
            "sa dec": "Sa Đéc",
            "cao lanh": "Cao Lãnh",
            "tram chim": "Tam Nông",
            "tien giang": "Mỹ Tho - Tiền Giang",
            "my tho": "Mỹ Tho - Tiền Giang",
            "cai be": "Cái Bè",
        },
    },
    {
        "code": "vinh-long",
        "name": "Vĩnh Long",
        "short_name": "Vĩnh Long",
        "type": "province",
        "region": "Miền Nam",
        "sub_region": "Đồng bằng sông Cửu Long",
        "center_lat": 10.2537,
        "center_lon": 105.9722,
        "bbox": [9.52, 105.68, 10.42, 106.82],
        "merged_from": ["Vĩnh Long", "Bến Tre", "Trà Vinh"],
        "description": "Cù lao An Bình, vương quốc gốm đỏ Mang Thít hòa cùng xứ dừa Bến Tre và ao Bà Om, hàng trăm ngôi chùa Khmer cổ kính Trà Vinh.",
        "aliases": [
            "Vĩnh Long", "Vinh Long", "Cù lao An Bình", "Mang Thít",
            "Bến Tre", "Ben Tre", "Cồn Phụng", "Cái Mơn",
            "Trà Vinh", "Tra Vinh", "Ao Bà Om", "Biển Ba Động", "Chùa Âng"
        ],
        "sub_areas": {
            "ben tre": "Bến Tre",
            "con phung": "Bến Tre",
            "tra vinh": "Trà Vinh",
            "ao ba om": "Trà Vinh",
            "an binh": "Vĩnh Long",
        },
    },
    {
        "code": "an-giang",
        "name": "An Giang",
        "short_name": "An Giang",
        "type": "province",
        "region": "Miền Nam",
        "sub_region": "Đồng bằng sông Cửu Long",
        "center_lat": 10.5216,
        "center_lon": 105.1259,
        "bbox": [9.20, 103.40, 10.98, 105.60],
        "merged_from": ["An Giang", "Kiên Giang"],
        "description": "Đảo ngọc Phú Quốc, Nam Du, Hà Tiên (Kiên Giang) kết nối rừng tràm Trà Sư, núi Cấm, Miếu Bà Chúa Xứ Châu Đốc và vùng Thất Sơn.",
        "aliases": [
            "An Giang", "Châu Đốc", "Chau Doc", "Long Xuyên", "Trà Sư", "Núi Cấm", "Tri Tôn",
            "Kiên Giang", "Kien Giang", "Phú Quốc", "Phu Quoc", "Rạch Giá", "Hà Tiên", "Nam Du", "Hòn Sơn"
        ],
        "sub_areas": {
            "phu quoc": "Phú Quốc",
            "dao ngoc": "Phú Quốc",
            "kien giang": "Phú Quốc",
            "rach gia": "Phú Quốc",
            "ha tien": "Hà Tiên",
            "nam du": "Nam Du",
            "chau doc": "Châu Đốc",
            "tra su": "Châu Đốc",
            "long xuyen": "Long Xuyên",
        },
    },
    {
        "code": "ca-mau",
        "name": "Cà Mau",
        "short_name": "Cà Mau",
        "type": "province",
        "region": "Miền Nam",
        "sub_region": "Đồng bằng sông Cửu Long",
        "center_lat": 9.1768,
        "center_lon": 105.1524,
        "bbox": [8.40, 104.70, 9.65, 105.90],
        "merged_from": ["Cà Mau", "Bạc Liêu"],
        "description": "Đất Mũi cực Nam Tổ quốc, rừng ngập mặn U Minh Hạ, Hòn Đá Bạc kết nối Nhà Công tử Bạc Liêu, cánh đồng điện gió và Chùa Xiêm Cán.",
        "aliases": [
            "Cà Mau", "Ca Mau", "Đất Mũi", "Mũi Cà Mau", "U Minh Hạ", "Hòn Đá Bạc",
            "Bạc Liêu", "Bac Lieu", "Công tử Bạc Liêu", "Điện gió Bạc Liêu", "Chùa Xiêm Cán"
        ],
        "sub_areas": {
            "dat mui": "Đất Mũi",
            "mui ca mau": "Đất Mũi",
            "bac lieu": "Bạc Liêu",
            "u minh ha": "U Minh Hạ",
        },
    },
]

# Fast lookup indexes built once at import time
_PROVINCE_BY_CODE: Dict[str, Dict[str, Any]] = {}
_PROVINCE_BY_NORM_NAME: Dict[str, Dict[str, Any]] = {}
_ALIAS_INDEX: Dict[str, tuple[Dict[str, Any], Optional[str]]] = {}


def _build_indexes() -> None:
    for prov in VIETNAM_PROVINCES_2025:
        _PROVINCE_BY_CODE[prov["code"]] = prov
        for key in (prov["name"], prov["short_name"], prov["code"].replace("-", " ")):
            norm = normalize_place_text(key)
            if norm:
                _PROVINCE_BY_NORM_NAME[norm] = prov

        sub_areas_map = prov.get("sub_areas", {})
        # Register explicit sub_areas first
        for alias_key, canonical_sub in sub_areas_map.items():
            norm_a = normalize_place_text(alias_key)
            if norm_a and norm_a not in _ALIAS_INDEX:
                _ALIAS_INDEX[norm_a] = (prov, canonical_sub)

        # Register merged_from names
        for old_name in prov.get("merged_from", []):
            norm_old = normalize_place_text(old_name)
            if norm_old and norm_old not in _PROVINCE_BY_NORM_NAME and norm_old not in _ALIAS_INDEX:
                sub = sub_areas_map.get(norm_old)
                _ALIAS_INDEX[norm_old] = (prov, sub)

        # Register general aliases
        for alias in prov.get("aliases", []):
            norm_a = normalize_place_text(alias)
            if not norm_a:
                continue
            if norm_a not in _ALIAS_INDEX:
                sub = sub_areas_map.get(norm_a)
                _ALIAS_INDEX[norm_a] = (prov, sub)


_build_indexes()


def get_province_by_code(code: str) -> Optional[Dict[str, Any]]:
    return _PROVINCE_BY_CODE.get((code or "").strip().lower())


def resolve_province(query: Optional[str]) -> Optional[Dict[str, Any]]:
    """
    Resolve any Vietnamese province name, pre-2025 merged province name,
    or famous tourist sub-area (e.g. 'Hội An', 'Đà Lạt', 'Phú Quốc', 'Sa Pa', 'Mũi Né', 'Vũng Tàu')
    to its canonical 2025 province record and optional `sub_area`.

    Returns:
        {
            "province": <province dict>,
            "city": <canonical 2025 name e.g. 'TP. Đà Nẵng'>,
            "code": <province code e.g. 'da-nang'>,
            "sub_area": <optional sub_area string or None>,
            "matched_via": "exact" | "alias" | "substring"
        }
        or None if no Vietnamese province matches.
    """
    if not query or not isinstance(query, str):
        return None

    raw = query.strip()
    if not raw:
        return None

    # 1. Exact code match
    if raw.lower() in _PROVINCE_BY_CODE:
        prov = _PROVINCE_BY_CODE[raw.lower()]
        return {
            "province": prov,
            "city": prov["name"],
            "code": prov["code"],
            "sub_area": None,
            "matched_via": "exact",
        }

    norm = normalize_place_text(raw)
    if not norm:
        return None

    # 2. Exact canonical name match
    if norm in _PROVINCE_BY_NORM_NAME:
        prov = _PROVINCE_BY_NORM_NAME[norm]
        return {
            "province": prov,
            "city": prov["name"],
            "code": prov["code"],
            "sub_area": None,
            "matched_via": "exact",
        }

    # 3. Exact alias / old province / tourist sub-area match
    if norm in _ALIAS_INDEX:
        prov, sub_area = _ALIAS_INDEX[norm]
        return {
            "province": prov,
            "city": prov["name"],
            "code": prov["code"],
            "sub_area": sub_area,
            "matched_via": "alias",
        }

    # 4. Longest substring match (for free-text prompts like "du lịch Hội An 3 ngày")
    best_match: Optional[tuple[int, Dict[str, Any], Optional[str]]] = None

    for key, prov in _PROVINCE_BY_NORM_NAME.items():
        if len(key) >= 3 and re.search(rf"(^|\s){re.escape(key)}(\s|$)", norm):
            if best_match is None or len(key) > best_match[0]:
                best_match = (len(key), prov, None)

    for key, (prov, sub_area) in _ALIAS_INDEX.items():
        if len(key) >= 3 and re.search(rf"(^|\s){re.escape(key)}(\s|$)", norm):
            if best_match is None or len(key) > best_match[0]:
                best_match = (len(key), prov, sub_area)

    if best_match:
        _, prov, sub_area = best_match
        return {
            "province": prov,
            "city": prov["name"],
            "code": prov["code"],
            "sub_area": sub_area,
            "matched_via": "substring",
        }

    return None


def get_city_query_variants(city: Optional[str]) -> List[str]:
    """
    Return deduplicated candidate `city` strings for Supabase `pois.city` queries
    so both legacy v1 short names ('Hà Nội', 'Đà Nẵng', 'Huế', 'Hải Phòng', 'Cần Thơ')
    and canonical 2025 names ('TP. Hà Nội', 'TP. Đà Nẵng', ...) match seamlessly.
    """
    if not city or not isinstance(city, str):
        return []
    raw = city.strip()
    if not raw:
        return []

    variants: List[str] = []

    def _add(val: Optional[str]) -> None:
        if val:
            cleaned = val.strip()
            if cleaned and cleaned not in variants:
                variants.append(cleaned)

    resolved = resolve_province(raw)
    if resolved:
        prov = resolved["province"]
        canonical = prov["name"]
        short = prov["short_name"]
        _add(canonical)
        _add(short)
        if canonical.startswith("TP. "):
            _add(canonical[4:])
        elif prov.get("type") == "city" and not short.startswith("TP. "):
            _add(f"TP. {short}")
    else:
        _add(raw)
        if raw.startswith("TP. "):
            _add(raw[4:])

    return variants


def list_all_provinces() -> List[Dict[str, Any]]:
    """Return lightweight metadata list for all 34 provinces (API/UI friendly)."""
    return [
        {
            "code": p["code"],
            "name": p["name"],
            "short_name": p["short_name"],
            "type": p["type"],
            "region": p["region"],
            "sub_region": p["sub_region"],
            "center_lat": p["center_lat"],
            "center_lon": p["center_lon"],
            "merged_from": p["merged_from"],
            "aliases": p["aliases"],
            "description": p["description"],
        }
        for p in VIETNAM_PROVINCES_2025
    ]

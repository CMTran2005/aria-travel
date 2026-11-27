import { Landmark, Trees, Utensils, Activity } from "lucide-react";

export interface RegionCity {
  code: string;
  name: string; // Official 2025 name (Resolution 202/2025/QH15)
  shortName: string;
  type: "city" | "province";
  mergedFrom: string[];
  aliases: string[];
  featuredSubAreas?: string[];
  desc: string;
}

export interface RegionData {
  id: string;
  name: string;
  scope: "domestic" | "international";
  cities: RegionCity[];
}

export function normalizeVietnamese(text: string): string {
  return (text || "")
    .replace(/đ/g, "d")
    .replace(/Đ/g, "D")
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .trim();
}

/**
 * Exact 34 Provinces & Centrally-Governed Cities of Vietnam after 2025 Merger
 * (National Assembly Resolution 202/2025/QH15):
 * - Miền Bắc: 15 (TP. Hà Nội, TP. Hải Phòng, Cao Bằng, Điện Biên, Lai Châu, Lạng Sơn, Sơn La,
 *                 Quảng Ninh, Tuyên Quang, Lào Cai, Thái Nguyên, Phú Thọ, Bắc Ninh, Hưng Yên, Ninh Bình)
 * - Miền Trung: 11 (TP. Huế, TP. Đà Nẵng, Thanh Hóa, Nghệ An, Hà Tĩnh, Quảng Trị, Quảng Ngãi,
 *                   Gia Lai, Đắk Lắk, Khánh Hòa, Lâm Đồng)
 * - Miền Nam: 8 (TP. Hồ Chí Minh, TP. Cần Thơ, Đồng Nai, Tây Ninh, Đồng Tháp, Vĩnh Long, An Giang, Cà Mau)
 */
export const REGIONS_DATA: RegionData[] = [
  {
    id: "mien-bac",
    name: "Miền Bắc (15 tỉnh/TP)",
    scope: "domestic",
    cities: [
      {
        code: "ha-noi",
        name: "TP. Hà Nội",
        shortName: "Hà Nội",
        type: "city",
        mergedFrom: ["TP. Hà Nội"],
        aliases: ["Hà Nội", "Hanoi", "Hoàn Kiếm", "Phố cổ", "Ba Vì", "Chùa Hương", "Bát Tràng"],
        featuredSubAreas: ["Hoàn Kiếm", "Ba Đình", "Tây Hồ", "Ba Vì"],
        desc: "Thủ đô nghìn năm văn hiến, Hồ Gươm, 36 phố phường, Văn Miếu và ẩm thực tinh hoa.",
      },
      {
        code: "hai-phong",
        name: "TP. Hải Phòng",
        shortName: "Hải Phòng",
        type: "city",
        mergedFrom: ["TP. Hải Phòng", "Hải Dương"],
        aliases: ["Hải Phòng", "Hải Dương", "Cát Bà", "Vịnh Lan Hạ", "Đồ Sơn", "Côn Sơn", "Kiếp Bạc"],
        featuredSubAreas: ["Cát Bà", "Đồ Sơn", "Hải Dương"],
        desc: "Thành phố cảng hoa phượng đỏ, đảo Cát Bà, vịnh Lan Hạ cùng di sản Côn Sơn - Kiếp Bạc (Hải Dương).",
      },
      {
        code: "quang-ninh",
        name: "Quảng Ninh",
        shortName: "Quảng Ninh",
        type: "province",
        mergedFrom: ["Quảng Ninh"],
        aliases: ["Hạ Long", "Vịnh Hạ Long", "Yên Tử", "Cô Tô", "Quan Lạn", "Bình Liêu", "Móng Cái"],
        featuredSubAreas: ["Hạ Long", "Uông Bí - Yên Tử", "Cô Tô - Vân Đồn", "Bình Liêu"],
        desc: "Di sản thiên nhiên thế giới Vịnh Hạ Long, Yên Tử, đảo Cô Tô và sống lưng khủng long Bình Liêu.",
      },
      {
        code: "lao-cai",
        name: "Lào Cai",
        shortName: "Lào Cai",
        type: "province",
        mergedFrom: ["Lào Cai", "Yên Bái"],
        aliases: ["Sa Pa", "Sapa", "Fansipan", "Yên Bái", "Mù Cang Chải", "Bắc Hà", "Y Tý", "Hồ Thác Bà"],
        featuredSubAreas: ["Sa Pa", "Mù Cang Chải", "Bắc Hà", "Yên Bái"],
        desc: "Thủ phủ Tây Bắc với Sa Pa, đỉnh Fansipan, chợ phiên Bắc Hà và ruộng bậc thang Mù Cang Chải (Yên Bái).",
      },
      {
        code: "tuyen-quang",
        name: "Tuyên Quang",
        shortName: "Tuyên Quang",
        type: "province",
        mergedFrom: ["Tuyên Quang", "Hà Giang"],
        aliases: ["Hà Giang", "Đồng Văn", "Mã Pí Lèng", "Lũng Cú", "Hoàng Su Phì", "Na Hang", "Tân Trào"],
        featuredSubAreas: ["Đồng Văn", "Hà Giang", "Hoàng Su Phì", "Na Hang"],
        desc: "Cao nguyên đá Đồng Văn, đèo Mã Pí Lèng, cột cờ Lũng Cú (Hà Giang) kết nối hồ Na Hang và Tân Trào.",
      },
      {
        code: "ninh-binh",
        name: "Ninh Bình",
        shortName: "Ninh Bình",
        type: "province",
        mergedFrom: ["Ninh Bình", "Hà Nam", "Nam Định"],
        aliases: ["Tràng An", "Tam Cốc", "Hang Múa", "Bái Đính", "Hà Nam", "Tam Chúc", "Nam Định", "Đền Trần"],
        featuredSubAreas: ["Tràng An - Hoa Lư", "Hà Nam", "Nam Định"],
        desc: "Di sản UNESCO Tràng An - Tam Cốc, Hang Múa kết nối chùa Tam Chúc (Hà Nam) và Đền Trần (Nam Định).",
      },
      {
        code: "cao-bang",
        name: "Cao Bằng",
        shortName: "Cao Bằng",
        type: "province",
        mergedFrom: ["Cao Bằng"],
        aliases: ["Bản Giốc", "Thác Bản Giốc", "Pác Bó", "Ngườm Ngao", "Núi Mắt Thần", "Trùng Khánh"],
        featuredSubAreas: ["Trùng Khánh", "Hà Quảng"],
        desc: "Công viên địa chất toàn cầu Non Nước Cao Bằng, thác Bản Giốc, hang Pác Bó và núi Mắt Thần.",
      },
      {
        code: "son-la",
        name: "Sơn La",
        shortName: "Sơn La",
        type: "province",
        mergedFrom: ["Sơn La"],
        aliases: ["Mộc Châu", "Tà Xùa", "Bắc Yên", "Quỳnh Nhai", "Ngọc Chiến"],
        featuredSubAreas: ["Mộc Châu", "Tà Xùa", "Quỳnh Nhai"],
        desc: "Cao nguyên chè Mộc Châu, thiên đường săn mây Tà Xùa, nhà tù Sơn La và hồ sông Đà.",
      },
      {
        code: "dien-bien",
        name: "Điện Biên",
        shortName: "Điện Biên",
        type: "province",
        mergedFrom: ["Điện Biên"],
        aliases: ["Điện Biên Phủ", "Mường Thanh", "A Pa Chải", "Pha Đin", "Mường Phăng"],
        featuredSubAreas: ["Điện Biên Phủ", "Mường Phăng", "Mường Nhé"],
        desc: "Di tích chiến thắng Điện Biên Phủ, cánh đồng Mường Thanh, đèo Pha Đin và cực Tây A Pa Chải.",
      },
      {
        code: "lai-chau",
        name: "Lai Châu",
        shortName: "Lai Châu",
        type: "province",
        mergedFrom: ["Lai Châu"],
        aliases: ["Ô Quy Hồ", "Sìn Hồ", "Sin Suối Hồ", "Cầu kính Rồng Mây", "Tam Đường"],
        featuredSubAreas: ["Tam Đường", "Sìn Hồ", "Phong Thổ"],
        desc: "Đèo Ô Quy Hồ, cầu kính Rồng Mây, cao nguyên Sìn Hồ và bản du lịch ASEAN Sin Suối Hồ.",
      },
      {
        code: "lang-son",
        name: "Lạng Sơn",
        shortName: "Lạng Sơn",
        type: "province",
        mergedFrom: ["Lạng Sơn"],
        aliases: ["Mẫu Sơn", "Bắc Sơn", "Hữu Lũng", "Tam Thanh", "Đồng Đăng", "Kỳ Lừa"],
        featuredSubAreas: ["Mẫu Sơn", "Bắc Sơn", "Hữu Lũng"],
        desc: "Đỉnh Mẫu Sơn, động Tam Thanh, thung lũng Bắc Sơn, thảo nguyên Đồng Lâm và vịt quay xứ Lạng.",
      },
      {
        code: "thai-nguyen",
        name: "Thái Nguyên",
        shortName: "Thái Nguyên",
        type: "province",
        mergedFrom: ["Thái Nguyên", "Bắc Kạn"],
        aliases: ["Bắc Kạn", "Hồ Ba Bể", "Tân Cương", "Hồ Núi Cốc", "ATK Định Hóa"],
        featuredSubAreas: ["Thái Nguyên", "Ba Bể - Bắc Kạn"],
        desc: "Đệ nhất danh trà Tân Cương, làng Thái Hải kết nối Vườn quốc gia và hồ Ba Bể kỳ vĩ (Bắc Kạn).",
      },
      {
        code: "phu-tho",
        name: "Phú Thọ",
        shortName: "Phú Thọ",
        type: "province",
        mergedFrom: ["Phú Thọ", "Vĩnh Phúc", "Hòa Bình"],
        aliases: ["Đền Hùng", "Việt Trì", "Vĩnh Phúc", "Tam Đảo", "Hòa Bình", "Mai Châu", "Thung Nai", "Long Cốc"],
        featuredSubAreas: ["Việt Trì - Đền Hùng", "Tam Đảo - Vĩnh Phúc", "Mai Châu", "Hòa Bình"],
        desc: "Đất Tổ Đền Hùng, đồi chè Long Cốc kết nối Tam Đảo (Vĩnh Phúc) và thung lũng Mai Châu (Hòa Bình).",
      },
      {
        code: "bac-ninh",
        name: "Bắc Ninh",
        shortName: "Bắc Ninh",
        type: "province",
        mergedFrom: ["Bắc Ninh", "Bắc Giang"],
        aliases: ["Bắc Giang", "Kinh Bắc", "Đông Hồ", "Chùa Dâu", "Tây Yên Tử", "Chùa Vĩnh Nghiêm"],
        featuredSubAreas: ["TP. Bắc Ninh", "Bắc Giang", "Tây Yên Tử"],
        desc: "Miền Quan họ Kinh Bắc, tranh Đông Hồ, chùa Bút Tháp kết nối Tây Yên Tử và chùa Vĩnh Nghiêm (Bắc Giang).",
      },
      {
        code: "hung-yen",
        name: "Hưng Yên",
        shortName: "Hưng Yên",
        type: "province",
        mergedFrom: ["Hưng Yên", "Thái Bình"],
        aliases: ["Phố Hiến", "Làng Nôm", "Ecopark", "Thái Bình", "Chùa Keo", "Biển Vô Cực", "Cồn Vành"],
        featuredSubAreas: ["Phố Hiến - Hưng Yên", "Thái Bình"],
        desc: "Di tích Phố Hiến, làng Nôm cổ kính kết nối chùa Keo, biển Vô Cực và Cồn Vành (Thái Bình).",
      },
    ],
  },
  {
    id: "mien-trung",
    name: "Miền Trung & Tây Nguyên (11 tỉnh/TP)",
    scope: "domestic",
    cities: [
      {
        code: "da-nang",
        name: "TP. Đà Nẵng",
        shortName: "Đà Nẵng",
        type: "city",
        mergedFrom: ["TP. Đà Nẵng", "Quảng Nam"],
        aliases: ["Đà Nẵng", "Quảng Nam", "Hội An", "Bà Nà", "Bà Nà Hills", "Mỹ Sơn", "Cù Lao Chàm", "Mỹ Khê", "Sơn Trà"],
        featuredSubAreas: ["Hội An", "Sơn Trà", "Hải Châu", "Hòa Vang"],
        desc: "Thành phố biển đáng sống kết nối trọn vẹn Phố cổ Hội An, Thánh địa Mỹ Sơn, Bà Nà Hills và Cù Lao Chàm.",
      },
      {
        code: "hue",
        name: "TP. Huế",
        shortName: "Huế",
        type: "city",
        mergedFrom: ["Thừa Thiên Huế"],
        aliases: ["Huế", "Thừa Thiên Huế", "Đại Nội", "Lăng Cô", "Bạch Mã", "Phá Tam Giang"],
        featuredSubAreas: ["TP. Huế", "Lăng Cô", "Bạch Mã", "Phá Tam Giang"],
        desc: "Cố đô di sản UNESCO với Đại Nội, hệ thống lăng tẩm triều Nguyễn, sông Hương và ẩm thực cung đình.",
      },
      {
        code: "lam-dong",
        name: "Lâm Đồng",
        shortName: "Lâm Đồng",
        type: "province",
        mergedFrom: ["Lâm Đồng", "Bình Thuận", "Đắk Nông"],
        aliases: ["Đà Lạt", "Dalat", "Bảo Lộc", "Bình Thuận", "Phan Thiết", "Mũi Né", "Phú Quý", "Đắk Nông", "Tà Đùng"],
        featuredSubAreas: ["Đà Lạt", "Mũi Né - Phan Thiết", "Tà Đùng - Đắk Nông", "Bảo Lộc"],
        desc: "Thành phố ngàn hoa Đà Lạt kết nối biển cát Mũi Né - Phan Thiết (Bình Thuận) và hồ Tà Đùng (Đắk Nông).",
      },
      {
        code: "khanh-hoa",
        name: "Khánh Hòa",
        shortName: "Khánh Hòa",
        type: "province",
        mergedFrom: ["Khánh Hòa", "Ninh Thuận"],
        aliases: ["Nha Trang", "Cam Ranh", "Ninh Thuận", "Phan Rang", "Vĩnh Hy", "Hang Rái", "Mũi Dinh"],
        featuredSubAreas: ["Nha Trang", "Phan Rang - Vĩnh Hy", "Cam Ranh"],
        desc: "Vịnh biển Nha Trang, VinWonders kết nối vịnh Vĩnh Hy, Hang Rái và tháp Chăm Phan Rang (Ninh Thuận).",
      },
      {
        code: "gia-lai",
        name: "Gia Lai",
        shortName: "Gia Lai",
        type: "province",
        mergedFrom: ["Gia Lai", "Bình Định"],
        aliases: ["Pleiku", "Chư Đăng Ya", "Biển Hồ", "Bình Định", "Quy Nhơn", "Kỳ Co", "Eo Gió", "Tây Sơn"],
        featuredSubAreas: ["Quy Nhơn", "Pleiku"],
        desc: "Biển Hồ T'nưng, núi lửa Chư Đăng Ya kết nối thiên đường biển Kỳ Co, Eo Gió và Quy Nhơn (Bình Định).",
      },
      {
        code: "dak-lak",
        name: "Đắk Lắk",
        shortName: "Đắk Lắk",
        type: "province",
        mergedFrom: ["Đắk Lắk", "Phú Yên"],
        aliases: ["Buôn Ma Thuột", "BMT", "Buôn Đôn", "Hồ Lắk", "Phú Yên", "Tuy Hòa", "Ghềnh Đá Đĩa", "Mũi Điện"],
        featuredSubAreas: ["Buôn Ma Thuột", "Tuy Hòa - Phú Yên"],
        desc: "Thủ phủ cà phê Buôn Ma Thuột, thác Dray Nur kết nối Ghềnh Đá Đĩa, Mũi Điện, Tuy Hòa (Phú Yên).",
      },
      {
        code: "quang-tri",
        name: "Quảng Trị",
        shortName: "Quảng Trị",
        type: "province",
        mergedFrom: ["Quảng Trị", "Quảng Bình"],
        aliases: ["Quảng Bình", "Phong Nha", "Đồng Hới", "Động Thiên Đường", "Nhật Lệ", "Vịnh Mốc", "Khe Sanh"],
        featuredSubAreas: ["Phong Nha - Kẻ Bàng", "Đồng Hới - Quảng Bình", "Đông Hà - Quảng Trị"],
        desc: "Vương quốc hang động Phong Nha - Kẻ Bàng (Quảng Bình) nối liền Thành cổ Quảng Trị và địa đạo Vịnh Mốc.",
      },
      {
        code: "quang-ngai",
        name: "Quảng Ngãi",
        shortName: "Quảng Ngãi",
        type: "province",
        mergedFrom: ["Quảng Ngãi", "Kon Tum"],
        aliases: ["Lý Sơn", "Đảo Lý Sơn", "Kon Tum", "Măng Đen", "Kon Klor", "Sa Huỳnh"],
        featuredSubAreas: ["Đảo Lý Sơn", "Măng Đen", "Kon Tum"],
        desc: "Đảo núi lửa Lý Sơn kết nối cao nguyên rừng thông Măng Đen và Nhà thờ gỗ Kon Tum.",
      },
      {
        code: "thanh-hoa",
        name: "Thanh Hóa",
        shortName: "Thanh Hóa",
        type: "province",
        mergedFrom: ["Thanh Hóa"],
        aliases: ["Sầm Sơn", "Pù Luông", "Thành Nhà Hồ", "Lam Kinh", "Hải Tiến", "Bến En"],
        featuredSubAreas: ["Pù Luông", "Sầm Sơn", "TP. Thanh Hóa"],
        desc: "Khu bảo tồn Pù Luông, biển Sầm Sơn, Thành Nhà Hồ di sản UNESCO và suối cá thần Cẩm Lương.",
      },
      {
        code: "nghe-an",
        name: "Nghệ An",
        shortName: "Nghệ An",
        type: "province",
        mergedFrom: ["Nghệ An"],
        aliases: ["Vinh", "Cửa Lò", "Kim Liên", "Làng Sen", "Pù Mát", "Thanh Chương"],
        featuredSubAreas: ["Vinh", "Cửa Lò", "Nam Đàn", "Con Cuông"],
        desc: "Quê hương Bác Hồ Làng Sen - Kim Liên, biển Cửa Lò, đảo chè Thanh Chương và VQG Pù Mát.",
      },
      {
        code: "ha-tinh",
        name: "Hà Tĩnh",
        shortName: "Hà Tĩnh",
        type: "province",
        mergedFrom: ["Hà Tĩnh"],
        aliases: ["Thiên Cầm", "Chùa Hương Tích", "Ngã ba Đồng Lộc", "Hồ Kẻ Gỗ", "Nghi Xuân"],
        featuredSubAreas: ["Thiên Cầm", "Can Lộc", "TP. Hà Tĩnh"],
        desc: "Biển Thiên Cầm, chùa Hương Tích, Ngã ba Đồng Lộc, hồ Kẻ Gỗ và Khu lưu niệm Nguyễn Du.",
      },
    ],
  },
  {
    id: "mien-nam",
    name: "Miền Nam (8 tỉnh/TP)",
    scope: "domestic",
    cities: [
      {
        code: "ho-chi-minh",
        name: "TP. Hồ Chí Minh",
        shortName: "TP. Hồ Chí Minh",
        type: "city",
        mergedFrom: ["TP. Hồ Chí Minh", "Bình Dương", "Bà Rịa - Vũng Tàu"],
        aliases: ["Sài Gòn", "HCM", "HCMC", "Bình Dương", "Vũng Tàu", "Bà Rịa", "Côn Đảo", "Hồ Tràm", "Củ Chi"],
        featuredSubAreas: ["Trung tâm Sài Gòn", "Vũng Tàu", "Côn Đảo", "Hồ Tràm", "Bình Dương"],
        desc: "Siêu đô thị sôi động nhất Việt Nam kết hợp biển Vũng Tàu, Hồ Tràm, đảo Côn Đảo và Bình Dương.",
      },
      {
        code: "an-giang",
        name: "An Giang",
        shortName: "An Giang",
        type: "province",
        mergedFrom: ["An Giang", "Kiên Giang"],
        aliases: ["Kiên Giang", "Phú Quốc", "Châu Đốc", "Trà Sư", "Long Xuyên", "Hà Tiên", "Nam Du", "Núi Cấm"],
        featuredSubAreas: ["Phú Quốc", "Châu Đốc", "Hà Tiên", "Nam Du"],
        desc: "Đảo ngọc Phú Quốc, Nam Du, Hà Tiên (Kiên Giang) kết nối rừng tràm Trà Sư và Miếu Bà Châu Đốc.",
      },
      {
        code: "can-tho",
        name: "TP. Cần Thơ",
        shortName: "Cần Thơ",
        type: "city",
        mergedFrom: ["TP. Cần Thơ", "Sóc Trăng", "Hậu Giang"],
        aliases: ["Cần Thơ", "Cái Răng", "Ninh Kiều", "Sóc Trăng", "Hậu Giang", "Chùa Dơi", "Lung Ngọc Hoàng"],
        featuredSubAreas: ["Ninh Kiều - Cái Răng", "Sóc Trăng", "Hậu Giang"],
        desc: "Thủ phủ miền Tây với chợ nổi Cái Răng, chùa Khmer Sóc Trăng và rừng tràm Lung Ngọc Hoàng (Hậu Giang).",
      },
      {
        code: "ca-mau",
        name: "Cà Mau",
        shortName: "Cà Mau",
        type: "province",
        mergedFrom: ["Cà Mau", "Bạc Liêu"],
        aliases: ["Đất Mũi", "Mũi Cà Mau", "U Minh Hạ", "Bạc Liêu", "Công tử Bạc Liêu", "Điện gió Bạc Liêu"],
        featuredSubAreas: ["Đất Mũi", "Bạc Liêu", "TP. Cà Mau"],
        desc: "Cực Nam Đất Mũi, rừng U Minh Hạ kết nối Nhà Công tử Bạc Liêu, điện gió và Chùa Xiêm Cán.",
      },
      {
        code: "dong-nai",
        name: "Đồng Nai",
        shortName: "Đồng Nai",
        type: "province",
        mergedFrom: ["Đồng Nai", "Bình Phước"],
        aliases: ["Biên Hòa", "Cát Tiên", "Hồ Trị An", "Bình Phước", "Bù Gia Mập", "Núi Bà Rá", "Sóc Bom Bo"],
        featuredSubAreas: ["Biên Hòa", "Cát Tiên", "Bình Phước"],
        desc: "VQG Cát Tiên, hồ Trị An, núi Chứa Chan kết nối VQG Bù Gia Mập và Sóc Bom Bo (Bình Phước).",
      },
      {
        code: "tay-ninh",
        name: "Tây Ninh",
        shortName: "Tây Ninh",
        type: "province",
        mergedFrom: ["Tây Ninh", "Long An"],
        aliases: ["Núi Bà Đen", "Tòa Thánh Cao Đài", "Hồ Dầu Tiếng", "Long An", "Làng nổi Tân Lập", "Tân An"],
        featuredSubAreas: ["Tây Ninh", "Long An"],
        desc: "Nóc nhà Nam Bộ Núi Bà Đen, Tòa thánh Cao Đài kết nối rừng tràm Làng nổi Tân Lập (Long An).",
      },
      {
        code: "dong-thap",
        name: "Đồng Tháp",
        shortName: "Đồng Tháp",
        type: "province",
        mergedFrom: ["Đồng Tháp", "Tiền Giang"],
        aliases: ["Sa Đéc", "Tràm Chim", "Xẻo Quýt", "Cao Lãnh", "Tiền Giang", "Mỹ Tho", "Cái Bè", "Thới Sơn"],
        featuredSubAreas: ["Sa Đéc", "Mỹ Tho - Tiền Giang", "Cao Lãnh"],
        desc: "Làng hoa Sa Đéc, VQG Tràm Chim kết nối cù lao Thới Sơn, chùa Vĩnh Tràng và Cái Bè (Tiền Giang).",
      },
      {
        code: "vinh-long",
        name: "Vĩnh Long",
        shortName: "Vĩnh Long",
        type: "province",
        mergedFrom: ["Vĩnh Long", "Bến Tre", "Trà Vinh"],
        aliases: ["Cù lao An Bình", "Mang Thít", "Bến Tre", "Cồn Phụng", "Trà Vinh", "Ao Bà Om", "Chùa Âng"],
        featuredSubAreas: ["Vĩnh Long", "Bến Tre", "Trà Vinh"],
        desc: "Gốm đỏ Mang Thít, cù lao An Bình kết nối xứ dừa Bến Tre và văn hóa chùa Khmer cổ Trà Vinh.",
      },
    ],
  },
];

export const ALL_PROVINCES_2025: RegionCity[] = REGIONS_DATA.flatMap((r) => r.cities);

export interface StyleItem {
  id: string;
  label: string;
  desc: string;
}

export interface StyleCategoryGroup {
  id: string;
  name: string;
  icon: any;
  items: StyleItem[];
}

export const CATEGORIZED_STYLES: StyleCategoryGroup[] = [
  {
    id: "culture_history",
    name: "Văn hóa & Di sản",
    icon: Landmark,
    items: [
      { id: "heritage", label: "Di sản & Công trình cổ", desc: "Phố cổ, đền miếu, hoàng thành, di tích kiến trúc" },
      { id: "history", label: "Lịch sử & Bảo tàng", desc: "Bảo tàng lịch sử, dấu ấn chiến tích, tư liệu chiến tranh" },
      { id: "craft_villages", label: "Làng nghề truyền thống", desc: "Làng gốm, đèn lồng, dệt lụa, làm nón dân gian" },
    ],
  },
  {
    id: "nature_sightseeing",
    name: "Thiên nhiên & Cảnh quan",
    icon: Trees,
    items: [
      { id: "nature", label: "Thắng cảnh thiên nhiên", desc: "Đồi thông, núi đá, rừng nguyên sinh, thác nước" },
      { id: "beach", label: "Biển đảo & Vịnh biển", desc: "Tắm biển, lặn san hô, hoàng hôn và bãi cát trải dài" },
      { id: "photography", label: "Check-in & Điểm chụp ảnh đẹp", desc: "Quán cafe view cao, điểm ngắm cảnh panorama sống ảo" },
    ],
  },
  {
    id: "culinary_lifestyle",
    name: "Ẩm thực & Đời sống địa phương",
    icon: Utensils,
    items: [
      { id: "street_food", label: "Ẩm thực đường phố & Đặc sản", desc: "Món ngon bản địa, quán ăn lâu đời, gánh hàng rong" },
      { id: "cafe_chill", label: "Quán cà phê & Không gian yên tĩnh", desc: "Thưởng thức cà phê đặc sản, đọc sách, ngắm phố xá" },
      { id: "local_market", label: "Chợ truyền thống & Mua sắm", desc: "Khám phá chợ đêm, mua quà lưu niệm, đồ thủ công" },
    ],
  },
  {
    id: "wellness_adventure",
    name: "Nghỉ ngơi & Hoạt động trải nghiệm",
    icon: Activity,
    items: [
      { id: "relaxation", label: "Nghỉ dưỡng & Tái tạo năng lượng", desc: "Tắm khoáng, spa trị liệu, không gian thanh bình" },
      { id: "outdoor", label: "Hoạt động ngoài trời & Vận động", desc: "Trekking đường mòn, chèo thuyền SUP, đạp xe đồng quê" },
      { id: "nightlife", label: "Giải trí về đêm & Bar/Pub", desc: "Acoustic bar, phố đi bộ náo nhiệt, thưởng thức cocktail" },
    ],
  },
];

export const GROUP_TYPES = [
  { id: "solo", label: "Đi một mình (Solo)" },
  { id: "couple", label: "Cặp đôi (Couple)" },
  { id: "friends", label: "Nhóm bạn bè" },
  { id: "family", label: "Gia đình" },
];

"""Curated Chinese names and safe text normalization for research affiliations.

The tracker uses machine translation for unfamiliar institutions, but common
Chinese universities and research institutes should use their established
Chinese names. This module centralizes those names so both enrichment and
final display normalization apply the same rules.
"""

import html
import re
import unicodedata


# Prefer official or widely established Chinese names for frequently indexed
# Chinese universities, hospitals, laboratories, and research institutes.
INSTITUTION_NAMES_ZH = {
    # Universities and colleges in mainland China.
    "Anhui University": "安徽大学",
    "Anyang Normal University": "安阳师范学院",
    "Beijing Institute of Petrochemical Technology": "北京石油化工学院",
    "Beijing University of Chemical Technology": "北京化工大学",
    "Beijing University of Technology": "北京工业大学",
    "Central China Normal University": "华中师范大学",
    "Central South University of Forestry and Technology": "中南林业科技大学",
    "Central South University": "中南大学",
    "Changzhou University": "常州大学",
    "Chengdu University": "成都大学",
    "China Three Gorges University": "三峡大学",
    "China University of Geosciences (Beijing)": "中国地质大学（北京）",
    "China University of Petroleum, East China": "中国石油大学（华东）",
    "Chinese University of Hong Kong, Shenzhen": "香港中文大学（深圳）",
    "Chongqing University of Education": "重庆第二师范学院",
    "Chongqing University": "重庆大学",
    "Dalian University of Technology": "大连理工大学",
    "Dezhou University": "德州学院",
    "Donghua University": "东华大学",
    "East China Normal University": "华东师范大学",
    "East China University of Science and Technology": "华东理工大学",
    "Eastern Institute of Technology, Ningbo": "宁波东方理工大学",
    "First Affiliated Hospital of Zhengzhou University": "郑州大学第一附属医院",
    "Fudan University": "复旦大学",
    "Fujian Institute of Research on the Structure of Matter": "福建物质结构研究所",
    "Fujian Medical University": "福建医科大学",
    "Fujian Normal University": "福建师范大学",
    "Fujian Science and Technology Innovation Laboratory for Optoelectronic Information of China": "福建省光电信息科技创新实验室",
    "Fuzhou University": "福州大学",
    "Gannan Medical University": "赣南医科大学",
    "Gannan Normal University": "赣南师范大学",
    "Great Bay University": "大湾区大学",
    "Guangdong University of Petrochemical Technology": "广东石油化工学院",
    "Guangxi Key Laboratory of Electrochemical and Magnetochemical Functional Materials": "广西电化学与磁化学功能材料重点实验室",
    "Guangxi Normal University": "广西师范大学",
    "Guangzhou Laboratory": "广州实验室",
    "Guilin University of Technology": "桂林理工大学",
    "Guizhou Minzu University": "贵州民族大学",
    "Guizhou University of Engineering Science": "贵州工程应用技术学院",
    "Guizhou University": "贵州大学",
    "Hainan University": "海南大学",
    "Hangzhou Normal University": "杭州师范大学",
    "Hebei University of Technology": "河北工业大学",
    "Hefei National Center for Physical Sciences at Nanoscale": "合肥微尺度物质科学国家研究中心",
    "Hefei University of Technology": "合肥工业大学",
    "Henan Agricultural University": "河南农业大学",
    "Henan Normal University": "河南师范大学",
    "Henan University": "河南大学",
    "Huanghuai University": "黄淮学院",
    "Huazhong University of Science and Technology": "华中科技大学",
    "Hubei Three Gorges Laboratory": "湖北三峡实验室",
    "Hunan Institute of Engineering": "湖南工程学院",
    "Hunan University of Science and Technology": "湖南科技大学",
    "Hunan University": "湖南大学",
    "Huzhou College": "湖州学院",
    "Inner Mongolia University": "内蒙古大学",
    "Institute of Coal Chemistry": "中国科学院山西煤炭化学研究所",
    "Jiangnan University": "江南大学",
    "Jiangsu Ocean University": "江苏海洋大学",
    "Jiangxi Normal University": "江西师范大学",
    "Jiangxi Science and Technology Normal University": "江西科技师范大学",
    "Jiangxi University of Science and Technology": "江西理工大学",
    "Jiangxi University of Traditional Chinese Medicine": "江西中医药大学",
    "Jilin University": "吉林大学",
    "Jinhua University of Vocational Technology": "金华职业技术大学",
    "Key Laboratory of Synthetic and Biological Colloids, Ministry of Education": "教育部合成与生物胶体重点实验室",
    "Kunming Institute of Precious Metals": "昆明贵金属研究所",
    "Kunming University": "昆明学院",
    "Lanzhou Institute of Chemical Physics": "兰州化学物理研究所",
    "Lanzhou University": "兰州大学",
    "Ludong University": "鲁东大学",
    "Nanchang Hangkong University": "南昌航空大学",
    "Nanchang University": "南昌大学",
    "Nanjing Agricultural University": "南京农业大学",
    "Nanjing Forestry University": "南京林业大学",
    "Nanjing Medical University": "南京医科大学",
    "Nanjing Tech University": "南京工业大学",
    "Nanjing University of Science and Technology": "南京理工大学",
    "Nanjing University": "南京大学",
    "Nankai University": "南开大学",
    "Ningbo Institute of Industrial Technology": "宁波工业技术研究院",
    "Ningbo University of Technology": "宁波工程学院",
    "Ningxia University": "宁夏大学",
    "North Sichuan Medical University": "川北医学院",
    "Northeastern University": "东北大学",
    "Northwestern Polytechnical University": "西北工业大学",
    "Peking University First Hospital": "北京大学第一医院",
    "Peking University": "北京大学",
    "Renmin University of China": "中国人民大学",
    "Shaanxi Academy of Sciences": "陕西省科学院",
    "Shaanxi Normal University": "陕西师范大学",
    "Shandong University": "山东大学",
    "Shanghai Innovation Institute": "上海创新研究院",
    "Shanghai Institute of Organic Chemistry": "中国科学院上海有机化学研究所",
    "Shanghai Institute of Pollution Control and Ecological Security": "上海污染控制与生态安全研究院",
    "Shanghai Jiao Tong University": "上海交通大学",
    "Shanghai University": "上海大学",
    "Shaoxing University": "绍兴文理学院",
    "Shenzhen University": "深圳大学",
    "Shihezi University": "石河子大学",
    "Sichuan University of Science and Engineering": "四川轻化工大学",
    "Sichuan University": "四川大学",
    "South China University of Technology": "华南理工大学",
    "Southern University of Science and Technology": "南方科技大学",
    "Southwest University": "西南大学",
    "State Key Laboratory of Advanced Technologies for Comprehensive Utilization of Platinum Metals": "铂族金属综合利用先进技术国家重点实验室",
    "State Key Laboratory of Chemical Engineering": "化学工程国家重点实验室",
    "State Key Laboratory of Elemental Organic Chemistry": "元素有机化学国家重点实验室",
    "State Key Laboratory of Materials-Oriented Chemical Engineering": "材料化学工程国家重点实验室",
    "State Key Laboratory of Metal Porous Materials": "金属多孔材料国家重点实验室",
    "State Key Laboratory of Modern Coordination Chemistry": "现代配位化学国家重点实验室",
    "State Key Laboratory of Natural and Biomimetic Drugs": "天然药物及仿生药物国家重点实验室",
    "State Key Laboratory of Organometallic Chemistry": "有机金属化学国家重点实验室",
    "State Key Laboratory of Structural Chemistry": "结构化学国家重点实验室",
    "State Key Laboratory of Supramolecular Structure and Materials": "超分子结构与材料国家重点实验室",
    "State Key Laboratory of Synthetic Chemistry": "合成化学国家重点实验室",
    "Sun Yat-sen University": "中山大学",
    "Taiyuan University of Technology": "太原理工大学",
    "Technical Institute of Physics and Chemistry": "中国科学院理化技术研究所",
    "Tianjin University": "天津大学",
    "Tongji University": "同济大学",
    "Tsinghua Shenzhen International Graduate School": "清华大学深圳国际研究生院",
    "Tsinghua University": "清华大学",
    "University of Chinese Academy of Sciences": "中国科学院大学",
    "University of Science and Technology of China": "中国科学技术大学",
    "Westlake University": "西湖大学",
    "Wuhan University": "武汉大学",
    "Xi'an Jiaotong University": "西安交通大学",
    "Xiamen University": "厦门大学",
    "Xidian University": "西安电子科技大学",
    "Xinjiang University": "新疆大学",
    "Yancheng Institute of Technology": "盐城工学院",
    "Yunnan Normal University": "云南师范大学",
    "Yunnan Open University": "云南开放大学",
    "Yunnan University": "云南大学",
    "Zhejiang Normal University": "浙江师范大学",
    "Zhejiang Sci-Tech University": "浙江理工大学",
    "Zhejiang University": "浙江大学",
    "Zhengzhou University": "郑州大学",
    "Zunyi Medical University": "遵义医科大学",

    # Common international institutions with stable Chinese names.
    "California Institute of Technology": "加州理工学院",
    "Cornell University": "康奈尔大学",
    "Harvard University": "哈佛大学",
    "Massachusetts Institute of Technology": "麻省理工学院",
    "Princeton University": "普林斯顿大学",
    "Rice University": "莱斯大学",
    "Scripps Research": "斯克里普斯研究所",
    "Stanford University": "斯坦福大学",
    "University of Bristol": "布里斯托大学",
    "University of California, Davis": "加州大学戴维斯分校",
    "University of California, Irvine": "加州大学欧文分校",
    "University of California, Santa Barbara": "加州大学圣塔芭芭拉分校",
    "University of California, Santa Cruz": "加州大学圣克鲁兹分校",
    "University of Edinburgh": "爱丁堡大学",
    "University of Oxford": "牛津大学",
    "University of Pennsylvania": "宾夕法尼亚大学",
    "University of Utah": "犹他大学",
    "University of Warwick": "华威大学",
    "University of Washington": "华盛顿大学",
}


# Preserve official Chinese institution names that legitimately begin with
# the country name, such as 中国科学技术大学 and 中国科学院.
KNOWN_CHINESE_INSTITUTION_NAMES = set(INSTITUTION_NAMES_ZH.values())


def clean_display_text(value):
    """Remove markup, entity encoding, invisible characters, and stray IDs."""
    text = html.unescape(str(value or ""))
    text = re.sub(r"<[^>]*>", " ", text)
    text = unicodedata.normalize("NFKC", text)
    text = re.sub(r"[\u200b-\u200f\u2060\ufeff]", "", text)
    text = re.sub(r"^\s*\d{3,}\s+(?=[A-Za-z\u3400-\u9fff])", "", text)
    return re.sub(r"\s+", " ", text).strip(" \t\r\n,，;；")


def normalize_institution_key(value):
    """Create a case- and punctuation-insensitive key for institution lookup."""
    text = clean_display_text(value).casefold()
    text = unicodedata.normalize("NFKD", text)
    text = text.encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


_NORMALIZED_INSTITUTION_NAMES_ZH = {
    normalize_institution_key(name): translated
    for name, translated in INSTITUTION_NAMES_ZH.items()
}


def institution_name_zh(english_name):
    """Return a curated Chinese institution name, or an empty string."""
    return _NORMALIZED_INSTITUTION_NAMES_ZH.get(
        normalize_institution_key(english_name),
        "",
    )


def has_chinese(value):
    """Return True when a translation contains at least one CJK character."""
    return bool(re.search(r"[\u3400-\u9fff]", str(value or "")))


def clean_chinese_institution(value, country_zh=""):
    """Remove duplicated country labels without damaging official school names."""
    text = clean_display_text(value).strip(" ,，")
    if not text or not country_zh:
        return text

    # Remove a country suffix first, but preserve country words inside names.
    if text.endswith(country_zh):
        text = text[:-len(country_zh)].rstrip(" ,，")

    # Some machine translations put the country before the institution. Do not
    # strip that prefix when it is part of a known official Chinese name.
    if text.startswith(country_zh) and text not in KNOWN_CHINESE_INSTITUTION_NAMES:
        text = text[len(country_zh):].strip(" ,，")

    return text

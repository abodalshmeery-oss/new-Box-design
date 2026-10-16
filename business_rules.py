"""business_rules.py
=====================
طبقة منطق العمل (Business Logic Layer - BLL).

هذا الملف جزء من فصل التطبيق إلى ثلاث طبقات (Three-Tier Architecture):

  1. طبقة البيانات (DAL)     -> database_handler.py
  2. طبقة منطق العمل (BLL)   -> هذا الملف (business_rules.py)
  3. طبقة العرض (Presentation) -> app.py (واجهة Tkinter)

كل الدوال هنا "نقية" (Pure Functions) قدر الإمكان: تستقبل بياناتها
(المواد الخام، أصناف الفاتورة...) كمعاملات صريحة ولا تعتمد على حالة
واجهة المستخدم، مما يجعلها قابلة للاختبار بمعزل عن Tkinter تماماً،
وقابلة لإعادة الاستخدام سواء من واجهة سطح المكتب الحالية أو من أي
واجهة أخرى مستقبلاً (ويب، API...).

app.py يستمر في الاحتفاظ بنفس أسماء الدوال والتوقيعات على FactoryApp
(convert_quantity وget_item_material_usage) لكنها الآن تُفوّض التنفيذ
لهذه الطبقة، حتى لا ينكسر أي من آلاف الاستدعاءات الموجودة بالفعل داخل
الواجهة.
"""

from __future__ import annotations

from typing import Any

# جدول التحويلات الآمنة بين الوحدات المتوافقة فقط (لا يمكن تحويل متر إلى
# كيلوجرام مثلاً)، نفس الجدول الموجود أصلاً في FactoryApp.convert_quantity
_UNIT_CONVERSIONS = {
    ("ملليمتر", "متر"): 0.001,
    ("متر", "ملليمتر"): 1000.0,
    ("جرام", "كيلو"): 0.001,
    ("كيلو", "جرام"): 1000.0,
}


def convert_quantity(quantity: Any, from_unit: str, to_unit: str) -> float:
    """تحويل كمية من وحدة إلى أخرى ضمن الوحدات المتوافقة فقط؛ أي وحدتين
    غير معروف التحويل بينهما تُرجعان الكمية كما هي بدون تغيير (سلوك آمن)."""
    quantity = float(quantity or 0)
    if from_unit == to_unit or not from_unit or not to_unit:
        return quantity
    factor = _UNIT_CONVERSIONS.get((from_unit, to_unit))
    return quantity * factor if factor else quantity


def compute_item_material_usage(item: dict, raw_materials: dict) -> dict[str, float]:
    """يحسب استهلاك المواد الخام لصنف واحد داخل الفاتورة (المادة
    الأساسية + المواد الإضافية الاختيارية + السولفان/التغليف)، مُحوَّلاً
    إلى وحدة تخزين كل مادة كما هي مسجلة في المخزون."""
    usage: dict[str, float] = {}

    mat_name = item.get("MaterialUsed", "")
    material_qty = item.get("MaterialQty", item.get("SheetsUsed", 0)) or 0
    entered_unit = item.get("MaterialUnit", "قطعة")
    if mat_name and material_qty:
        stock_unit = raw_materials.get(mat_name, {}).get("unit", entered_unit)
        usage[mat_name] = convert_quantity(material_qty, entered_unit, stock_unit)

    for em in item.get("ExtraMaterials", []) or []:
        em_name = em.get("material")
        em_qty_total = em.get("qty_total", 0) or 0
        if not em_name or not em_qty_total:
            continue
        em_unit = em.get("unit", raw_materials.get(em_name, {}).get("unit", "قطعة"))
        stock_unit = raw_materials.get(em_name, {}).get("unit", em_unit)
        usage[em_name] = usage.get(em_name, 0) + convert_quantity(em_qty_total, em_unit, stock_unit)

    brand = item.get("BrandSpecs", {})
    try:
        cello_length = float(brand.get("CellophaneLength", 0) or 0)
    except (TypeError, ValueError):
        cello_length = 0.0
    cello_unit = brand.get("CellophaneUnit", "متر")
    for cello_name in brand.get("Cellophane", []) or []:
        if cello_length <= 0:
            continue
        matching_name = next(
            (name for name in raw_materials
             if name == cello_name or cello_name in name or name in cello_name),
            None,
        )
        if matching_name:
            stock_unit = raw_materials[matching_name].get("unit", cello_unit)
            usage[matching_name] = usage.get(matching_name, 0) + convert_quantity(
                cello_length, cello_unit, stock_unit
            )
    return usage


def aggregate_material_usage(items: list[dict], raw_materials: dict) -> dict[str, float]:
    """يجمع استهلاك المواد لكل أصناف الفاتورة معاً في dict واحد
    {اسم المادة: الكمية الإجمالية}."""
    total_usage: dict[str, float] = {}
    for item in items:
        for mat_name, qty in compute_item_material_usage(item, raw_materials).items():
            total_usage[mat_name] = total_usage.get(mat_name, 0) + qty
    return total_usage


def check_stock_sufficiency(material_usage: dict[str, float], raw_materials: dict) -> list[str]:
    """يتحقق من كفاية المخزون لتغطية استهلاك مطلوب، ويرجع قائمة رسائل
    نصية بأي مواد ناقصة (قائمة فارغة = المخزون كافٍ لكل المواد)."""
    shortages = []
    for mat_name, material_qty in material_usage.items():
        available = raw_materials.get(mat_name, {}).get("stock", 0)
        unit = raw_materials.get(mat_name, {}).get("unit", "قطعة")
        if material_qty > available:
            shortages.append(
                f"• {mat_name}: مطلوب {material_qty:g} {unit}، المتوفر بالمخزون {available:g} فقط"
            )
    return shortages


def compute_total_cogs(material_usage: dict[str, float], raw_materials: dict) -> float:
    """تكلفة البضاعة المباعة (COGS) الإجمالية لاستهلاك مواد معين، بناءً
    على تكلفة الوحدة الحالية لكل مادة في المخزون."""
    total = 0.0
    for mat_name, material_qty in material_usage.items():
        if mat_name in raw_materials:
            total += material_qty * raw_materials[mat_name].get("unit_cost", 0.0)
    return total


def compute_invoice_totals(subtotal: float, vat_rate: float, shipping: float,
                            first_payment: float = 0.0, second_payment: float = 0.0) -> dict:
    """حسابات الفاتورة (الضريبة، الإجمالي، المتبقي) في مكان واحد بدلاً من
    تكرارها في أكثر من مكان بالواجهة، لضمان اتساق الحسابات دائماً."""
    vat_value = subtotal * (vat_rate / 100.0)
    grand_total = subtotal + vat_value + shipping
    remaining_balance = max(0.0, grand_total - first_payment - second_payment)
    return {
        "VAT": vat_value,
        "GrandTotal": grand_total,
        "RemainingBalance": remaining_balance,
    }

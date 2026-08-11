import random
from datetime import datetime
from functools import wraps
from flask import Flask, render_template, request, redirect, url_for, jsonify, session
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import text

app = Flask(__name__)
app.secret_key = "cashier_system_2026"
app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///cashier.db"

# ===== كلمات السر =====
SYSTEM_PASSWORD = "1234"
PROFIT_PASSWORD = "7788"
# =====================

db = SQLAlchemy(app)


class Product(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(200), nullable=False)
    cost_price = db.Column(db.Float, default=0.0, nullable=True)
    price = db.Column(db.Float, nullable=False)
    stock = db.Column(db.Integer, default=0)
    size = db.Column(db.String(10), default="")
    color = db.Column(db.String(50), default="")
    barcode = db.Column(db.String(100), unique=True, nullable=True)


class Invoice(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    total = db.Column(db.Float, nullable=False)
    subtotal = db.Column(db.Float, default=0.0)
    # قيمة خصم الفاتورة الكاملة بالجنيه (تُحسب تلقائياً من discount_percent، وتُعاد حسابها بعد أي استرجاع)
    discount = db.Column(db.Float, default=0.0)
    # نسبة خصم الفاتورة الكاملة كما أدخلها الكاشير، ثابتة لا تتغير مع الاسترجاع الجزئي
    discount_percent = db.Column(db.Float, default=0.0)
    # إجمالي خصومات القطع الفردية (المتبقية غير المرتجعة)
    item_discount_total = db.Column(db.Float, default=0.0)
    total_profit = db.Column(db.Float, default=0.0)
    date = db.Column(db.DateTime, default=datetime.now)
    # تُصبح True فقط عندما تُرتجع كل قطع الفاتورة (سواء دفعة واحدة أو بالتدريج)
    is_returned = db.Column(db.Boolean, default=False)
    payment_method = db.Column(db.String(20), default='cash')
    items = db.relationship('InvoiceItem', backref='invoice', cascade="all, delete-orphan")

    @property
    def is_partially_returned(self):
        """True لو فيه قطع اتردت لكن مش كل الفاتورة."""
        if self.is_returned:
            return False
        return any((item.returned_quantity or 0) > 0 for item in self.items)


class InvoiceItem(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    invoice_id = db.Column(db.Integer, db.ForeignKey('invoice.id'))
    product_id = db.Column(db.Integer, db.ForeignKey('product.id'))
    product_name = db.Column(db.String(200))
    quantity = db.Column(db.Integer)
    cost_price = db.Column(db.Float, default=0.0)
    price = db.Column(db.Float)
    # خصم بالجنيه على كامل كمية هذا السطر (وليس للقطعة الواحدة)
    discount = db.Column(db.Float, default=0.0)
    # عدد القطع اللي اتردت من هذا السطر (يمكن يكون جزء من الكمية أو كلها)
    returned_quantity = db.Column(db.Integer, default=0)

    @property
    def remaining_quantity(self):
        return self.quantity - (self.returned_quantity or 0)


def recalc_invoice_totals(invoice):
    """
    يعيد حساب إجمالي الفاتورة والربح والخصومات بناءً على الكميات المتبقية
    (بعد استبعاد أي قطع تم استرجاعها). يُستخدم بعد أي عملية استرجاع كلي أو جزئي،
    وكذلك بعد تصحيح سعر تكلفة منتج مؤثر على فواتير سابقة.
    """
    subtotal = 0.0
    item_discount_total = 0.0
    total_cost = 0.0

    for item in invoice.items:
        remaining_qty = item.remaining_quantity
        if remaining_qty <= 0:
            continue
        # نوزّع خصم السطر بالتساوي على وحداته لحساب الخصم الخاص بالكمية المتبقية فقط
        unit_discount = (item.discount or 0.0) / item.quantity if item.quantity else 0.0
        subtotal += item.price * remaining_qty
        item_discount_total += unit_discount * remaining_qty
        total_cost += (item.cost_price or 0.0) * remaining_qty

    subtotal_after_item_discount = subtotal - item_discount_total
    global_discount_amount = subtotal_after_item_discount * (invoice.discount_percent or 0.0) / 100.0
    global_discount_amount = max(0.0, min(global_discount_amount, subtotal_after_item_discount))

    invoice.subtotal = subtotal
    invoice.item_discount_total = item_discount_total
    invoice.discount = global_discount_amount
    invoice.total = max(0.0, subtotal_after_item_discount - global_discount_amount)
    invoice.total_profit = invoice.total - total_cost


def process_item_return(item, quantity):
    """
    يرجّع كمية محددة من سطر فاتورة: يزود المخزون ويُحدّث عدد القطع المرتجعة.
    يرجع عدد القطع اللي فعلاً اترجعت (يمكن يكون أقل من المطلوب لو تجاوز المتاح).
    """
    remaining = item.remaining_quantity
    quantity = min(quantity, remaining)
    if quantity <= 0:
        return 0

    product = db.session.get(Product, item.product_id)
    if product:
        product.stock += quantity

    item.returned_quantity = (item.returned_quantity or 0) + quantity
    return quantity


def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not session.get("logged_in"):
            return redirect(url_for("login"))
        return f(*args, **kwargs)
    return decorated_function


@app.route("/login", methods=["GET", "POST"])
def login():
    error = None
    if request.method == "POST":
        password = request.form.get("password", "")
        if password == SYSTEM_PASSWORD:
            session["logged_in"] = True
            return redirect(url_for("index"))
        else:
            error = "كلمة السر غلط، حاول تاني"
    return render_template("login.html", error=error)


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.route("/")
@login_required
def index():
    products = Product.query.all()
    return render_template("index.html", products=products)


@app.route("/products", methods=["GET", "POST"])
@login_required
def products():
    if request.method == "POST":
        try:
            product_id = request.form.get("product_id")
            name = request.form["name"].strip()
            cost_input = request.form.get("cost_price", "").strip()
            cost_price = float(cost_input) if cost_input else 0.0
            price = float(request.form["price"])
            stock = int(request.form["stock"])
            size = request.form.get("size", "").strip()
            color = request.form.get("color", "").strip()
            barcode_val = request.form.get("barcode", "").strip()

            if product_id:
                product = Product.query.get(product_id)
                if product:
                    is_scanner_submit = request.form.get("form_mode") == "scanner"
                    old_cost = product.cost_price or 0.0
                    if is_scanner_submit:
                        product.stock += stock
                    else:
                        product.name = name
                        product.cost_price = cost_price if cost_input else 0.0
                        product.price = price
                        product.stock = stock
                        product.size = size
                        product.color = color
                    if barcode_val:
                        product.barcode = barcode_val

                    if cost_input and cost_price > 0 and old_cost == 0.0:
                        affected_items = InvoiceItem.query.filter(
                            InvoiceItem.product_id == product.id,
                            InvoiceItem.cost_price == InvoiceItem.price
                        ).all()
                        affected_invoice_ids = set()
                        for inv_item in affected_items:
                            inv_item.cost_price = cost_price
                            affected_invoice_ids.add(inv_item.invoice_id)
                        for inv_id in affected_invoice_ids:
                            inv = Invoice.query.get(inv_id)
                            if inv and not inv.is_returned:
                                recalc_invoice_totals(inv)

                    db.session.commit()
                    return redirect(url_for("products"))

            existing_product = Product.query.filter_by(name=name, size=size, color=color).first()
            if not existing_product and barcode_val:
                existing_product = Product.query.filter_by(barcode=barcode_val).first()

            if existing_product:
                existing_product.stock += stock
                existing_product.price = price
                if cost_input:
                    existing_product.cost_price = cost_price
                db.session.commit()
                return redirect(url_for("products"))

            if not barcode_val:
                while True:
                    random_barcode = "".join([str(random.randint(0, 9)) for _ in range(12)])
                    exists = Product.query.filter_by(barcode=random_barcode).first()
                    if not exists:
                        barcode_val = random_barcode
                        break

            new_product = Product(
                name=name, cost_price=cost_price, price=price,
                stock=stock, size=size, color=color, barcode=barcode_val
            )
            db.session.add(new_product)
            db.session.commit()

        except Exception as e:
            print("الخطأ في الإضافة/التعديل هو:", e)
            db.session.rollback()
        return redirect(url_for("products"))

    products = Product.query.all()
    return render_template("products.html", products=products)


@app.route("/products/delete/<int:id>")
@login_required
def delete_product(id):
    product = Product.query.get_or_404(id)
    db.session.delete(product)
    db.session.commit()
    return redirect(url_for("products"))


@app.route("/api/product/barcode/<string:barcode_code>")
@login_required
def get_product_by_barcode(barcode_code):
    product = Product.query.filter_by(barcode=barcode_code.strip()).first()
    if product:
        return jsonify({
            "id": product.id, "name": product.name, "price": product.price,
            "cost_price": product.cost_price, "stock": product.stock,
            "size": product.size, "color": product.color, "barcode": product.barcode
        })
    return jsonify({"error": "هذا المنتج غير مسجل في النظام!"}), 404


@app.route("/invoice", methods=["POST"])
@login_required
def create_invoice():
    data = request.get_json()
    items = data.get("items", [])
    # نسبة خصم على الفاتورة كاملة (0-100)
    discount_percent = float(data.get("discount_percent", 0.0) or 0.0)
    discount_percent = max(0.0, min(100.0, discount_percent))
    payment_method = data.get("payment_method", "cash")

    if not items:
        return jsonify({"error": "مفيش منتجات"}), 400

    subtotal = 0.0
    item_discount_total = 0.0
    total_cost_items = 0.0

    # إنشاء الفاتورة أولاً
    invoice = Invoice(
        total=0, subtotal=0, discount=0, discount_percent=discount_percent,
        item_discount_total=0, total_profit=0, payment_method=payment_method
    )
    db.session.add(invoice)
    db.session.flush()  # هذا يضمن الحصول على invoice.id قبل الـ commit

    # الآن نستخدم حلقة تكرارية للمرور على كل منتج في الفاتورة
    for item in items:
        # استخدام db.session.get مباشرة (الطريقة الصحيحة لـ SQLAlchemy 2.0)
        product = db.session.get(Product, item["id"])

        if product:
            quantity = int(item["quantity"])
            if quantity <= 0:
                continue

            line_raw = product.price * quantity
            # خصم مباشر بالجنيه على هذا السطر (القطعة/المنتج) بالتحديد
            line_discount = float(item.get("discount", 0.0) or 0.0)
            line_discount = max(0.0, min(line_discount, line_raw))

            subtotal += line_raw
            item_discount_total += line_discount

            # حساب التكلفة
            effective_cost = product.cost_price if (product.cost_price and product.cost_price > 0) else product.price
            total_cost_items += (effective_cost * quantity)

            # تحديث المخزون
            product.stock -= quantity

            # إضافة عنصر الفاتورة
            invoice_item = InvoiceItem(
                invoice_id=invoice.id,
                product_id=product.id,
                product_name=product.name,
                quantity=quantity,
                cost_price=effective_cost,
                price=product.price,
                discount=line_discount
            )
            db.session.add(invoice_item)

    # حساب الإجماليات النهائية: أولاً خصومات القطع، بعدين خصم الفاتورة العام
    subtotal_after_item_discount = subtotal - item_discount_total
    global_discount_amount = subtotal_after_item_discount * discount_percent / 100.0

    invoice.subtotal = subtotal
    invoice.item_discount_total = item_discount_total
    invoice.discount = global_discount_amount
    invoice.total = max(0.0, subtotal_after_item_discount - global_discount_amount)
    invoice.total_profit = invoice.total - total_cost_items

    db.session.commit()
    return jsonify({"success": True, "invoice_id": invoice.id})


@app.route("/invoices/return/<int:id>")
@login_required
def return_invoice(id):
    """استرجاع الفاتورة بالكامل (كل القطع المتبقية غير المرتجعة)."""
    invoice = Invoice.query.get_or_404(id)
    if invoice.is_returned:
        return redirect(url_for("invoices"))

    for item in invoice.items:
        process_item_return(item, item.remaining_quantity)

    invoice.is_returned = True
    recalc_invoice_totals(invoice)
    db.session.commit()
    return redirect(url_for("invoices"))


@app.route("/invoices/return_item/<int:item_id>", methods=["POST"])
@login_required
def return_invoice_item(item_id):
    """استرجاع كمية محددة (جزء أو كل الكمية) من منتج معين داخل فاتورة، بدون التأثير على باقي الفاتورة."""
    item = InvoiceItem.query.get_or_404(item_id)
    invoice = item.invoice

    if invoice.is_returned:
        return jsonify({"error": "الفاتورة مرتجعة بالكامل بالفعل"}), 400

    data = request.get_json(silent=True) or {}
    try:
        quantity = int(data.get("quantity", 0))
    except (TypeError, ValueError):
        return jsonify({"error": "كمية غير صحيحة"}), 400

    remaining = item.remaining_quantity
    if remaining <= 0:
        return jsonify({"error": "لا يوجد كمية متبقية لاسترجاعها من هذا المنتج"}), 400
    if quantity <= 0:
        return jsonify({"error": "الكمية يجب أن تكون أكبر من صفر"}), 400
    if quantity > remaining:
        return jsonify({"error": f"الكمية المطلوبة أكبر من المتاح ({remaining})"}), 400

    returned_qty = process_item_return(item, quantity)

    # لو كل قطع الفاتورة اترجعت، نعتبر الفاتورة مرتجعة بالكامل
    if all(it.remaining_quantity <= 0 for it in invoice.items):
        invoice.is_returned = True

    recalc_invoice_totals(invoice)
    db.session.commit()

    return jsonify({
        "success": True,
        "returned_qty": returned_qty,
        "item_remaining": item.remaining_quantity,
        "invoice_total": invoice.total,
        "is_returned": invoice.is_returned
    })


@app.route("/invoices", methods=["GET"])
@login_required
def invoices():
    start_date_str = request.args.get("start_date")
    end_date_str = request.args.get("end_date")
    invoice_query = Invoice.query
    if start_date_str and end_date_str:
        from datetime import datetime, time
        start_date = datetime.strptime(start_date_str, "%Y-%m-%d")
        end_date = datetime.combine(datetime.strptime(end_date_str, "%Y-%m-%d"), time.max)
        invoice_query = invoice_query.filter(Invoice.date >= start_date, Invoice.date <= end_date)
    all_invoices = invoice_query.order_by(Invoice.date.desc()).all()
    return render_template("invoices.html", invoices=all_invoices, start_date=start_date_str, end_date=end_date_str)


@app.route("/api/verify-profit-password", methods=["POST"])
@login_required
def verify_profit_password():
    data = request.get_json()
    entered_password = data.get("password", "")
    if entered_password == PROFIT_PASSWORD:
        return jsonify({"success": True})
    return jsonify({"success": False, "error": "باسورد الأرباح غير صحيح!"}), 401


@app.route("/reports", methods=["GET"])
@login_required
def reports():
    start_date_str = request.args.get("start_date")
    end_date_str = request.args.get("end_date")
    invoice_query = Invoice.query
    product_count = Product.query.count()

    if start_date_str and end_date_str:
        from datetime import datetime, time
        start_date = datetime.strptime(start_date_str, "%Y-%m-%d")
        end_date = datetime.combine(datetime.strptime(end_date_str, "%Y-%m-%d"), time.max)
        invoice_query = invoice_query.filter(Invoice.date >= start_date, Invoice.date <= end_date)

    all_invoices = invoice_query.order_by(Invoice.date.desc()).all()
    active_invoices = [inv for inv in all_invoices if not inv.is_returned]

    total_sales = sum(inv.total for inv in active_invoices)
    total_profit = sum(inv.total_profit for inv in active_invoices)
    total_invoices = len(active_invoices)

    cash_sales = sum(inv.total for inv in active_invoices if inv.payment_method == 'cash')
    visa_sales = sum(inv.total for inv in active_invoices if inv.payment_method == 'visa')
    instapay_sales = sum(inv.total for inv in active_invoices if inv.payment_method == 'instapay')

    sales_by_date = {}
    for inv in sorted(active_invoices, key=lambda x: x.date):
        day_str = inv.date.strftime("%Y-%m-%d")
        sales_by_date[day_str] = sales_by_date.get(day_str, 0) + inv.total

    chart_labels = list(sales_by_date.keys())
    chart_data = list(sales_by_date.values())

    active_invoice_ids = [inv.id for inv in active_invoices]
    product_stats = {}
    if active_invoice_ids:
        items = InvoiceItem.query.filter(InvoiceItem.invoice_id.in_(active_invoice_ids)).all()
        for item in items:
            if item.product_name not in product_stats:
                product_stats[item.product_name] = {"qty": 0, "revenue": 0.0}
            product_stats[item.product_name]["qty"] += item.quantity
            product_stats[item.product_name]["revenue"] += item.price * item.quantity

    top_products = sorted(product_stats.items(), key=lambda x: x[1]["qty"], reverse=True)[:10]

    return render_template(
        "reports.html",
        total_sales=total_sales,
        total_profit=total_profit,
        total_invoices=total_invoices,
        total_products=product_count,
        cash_sales=cash_sales,
        visa_sales=visa_sales,
        instapay_sales=instapay_sales,
        start_date=start_date_str,
        end_date=end_date_str,
        chart_labels=chart_labels,
        chart_data=chart_data,
        invoices=all_invoices,
        top_products=top_products
    )


@app.route("/low-stock")
@login_required
def low_stock():
    threshold = int(request.args.get("threshold", 10))
    low_products = Product.query.filter(Product.stock <= threshold).order_by(Product.stock.asc()).all()
    return render_template("low_stock.html", products=low_products, threshold=threshold)


@app.route("/fix-costs", methods=["GET", "POST"])
@login_required
def fix_costs():
    if request.method == "POST":
        updated = 0
        for key, value in request.form.items():
            if key.startswith("cost_"):
                product_id = int(key.replace("cost_", ""))
                value = value.strip()
                if value:
                    cost = float(value)
                    product = Product.query.get(product_id)
                    if product and cost > 0:
                        product.cost_price = cost
                        affected_items = InvoiceItem.query.filter(
                            InvoiceItem.product_id == product.id,
                            InvoiceItem.cost_price == InvoiceItem.price
                        ).all()
                        affected_invoice_ids = set()
                        for inv_item in affected_items:
                            inv_item.cost_price = cost
                            affected_invoice_ids.add(inv_item.invoice_id)
                        for inv_id in affected_invoice_ids:
                            inv = Invoice.query.get(inv_id)
                            if inv and not inv.is_returned:
                                recalc_invoice_totals(inv)
                        updated += 1
        db.session.commit()
        return redirect(url_for("fix_costs", updated=updated))

    updated = request.args.get("updated", 0)
    all_products = Product.query.order_by(Product.name).all()
    missing_cost_products = [p for p in all_products if p.cost_price is None or p.cost_price <= 0]
    return render_template("fix_costs.html", products=missing_cost_products, updated=updated)


with app.app_context():
    db.create_all()
    # ترقية بسيطة لقاعدة البيانات: إضافة أي أعمدة جديدة لقواعد بيانات قديمة موجودة بالفعل.
    # كل ALTER TABLE بمفرده جوه try/except عشان لو العمود موجود مسبقاً محاولة الإضافة تفشل بهدوء.
    migration_statements = [
        "ALTER TABLE invoice ADD COLUMN payment_method VARCHAR(20) DEFAULT 'cash'",
        "ALTER TABLE invoice ADD COLUMN discount_percent FLOAT DEFAULT 0.0",
        "ALTER TABLE invoice ADD COLUMN item_discount_total FLOAT DEFAULT 0.0",
        "ALTER TABLE invoice_item ADD COLUMN discount FLOAT DEFAULT 0.0",
        "ALTER TABLE invoice_item ADD COLUMN returned_quantity INTEGER DEFAULT 0",
    ]
    with db.engine.connect() as conn:
        for statement in migration_statements:
            try:
                conn.execute(text(statement))
                conn.commit()
            except Exception:
                conn.rollback()


if __name__ == "__main__":
    app.run(debug=True)

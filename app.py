from flask import Flask, render_template, redirect, url_for, session, jsonify, request
from flask_sqlalchemy import SQLAlchemy

app = Flask(__name__)
app.secret_key = 'smartcheckout_secret_key'

# Database config
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///database.db'
db = SQLAlchemy(app)

# -----------------------
# Model
# -----------------------
class Product(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100))
    price = db.Column(db.Float)
    emoji = db.Column(db.String(10))

# -----------------------
# Routes
# -----------------------

@app.route('/')
def home():
    products = Product.query.all()
    cart = session.get('cart', [])
    cart_count = len(cart)
    return render_template('index.html', products=products, cart_count=cart_count)

@app.route('/add/<int:id>')
def add_to_cart(id):
    product = Product.query.get(id)
    if product:
        cart = session.get('cart', [])
        cart.append({'id': product.id, 'name': product.name, 'price': product.price})
        session['cart'] = cart
    return redirect(url_for('home'))

@app.route('/remove/<int:index>')
def remove_from_cart(index):
    cart = session.get('cart', [])
    if 0 <= index < len(cart):
        cart.pop(index)
        session['cart'] = cart
    return redirect(url_for('view_cart'))

@app.route('/cart')
def view_cart():
    cart = session.get('cart', [])
    total = sum(item['price'] for item in cart)
    return render_template('cart.html', cart=cart, total=total)

@app.route('/scan/<int:id>')
def scan_product(id):
    product = Product.query.get(id)
    if product:
        cart = session.get('cart', [])
        cart.append({'id': product.id, 'name': product.name, 'price': product.price})
        session['cart'] = cart
    return redirect(url_for('view_cart'))

@app.route('/scanner')
def scanner():
    return render_template('scanner.html')

@app.route('/payment')
def payment():
    cart = session.get('cart', [])
    if not cart:
        return redirect(url_for('view_cart'))
    total = sum(item['price'] for item in cart)
    return render_template('payment.html', cart=cart, total=total)

@app.route('/payment/success', methods=['POST'])
def payment_success():
    session['last_cart'] = session.get('cart', [])
    session['cart'] = []
    return redirect(url_for('order_success'))

@app.route('/order-success')
def order_success():
    import random
    last_cart = session.get('last_cart', [])
    total = sum(item['price'] for item in last_cart)
    order_id = random.randint(10000, 99999)
    return render_template('success.html', cart=last_cart, total=total, order_id=order_id)

@app.route('/clear')
def clear_cart():
    session['cart'] = []
    return redirect(url_for('home'))

# -----------------------
# Run App
# -----------------------
if __name__ == '__main__':
    with app.app_context():
        db.create_all()
        if Product.query.count() == 0:
            db.session.add(Product(name="Milk", price=50, emoji="🥛"))
            db.session.add(Product(name="Bread", price=30, emoji="🍞"))
            db.session.add(Product(name="Eggs (12)", price=80, emoji="🥚"))
            db.session.add(Product(name="Butter", price=55, emoji="🧈"))
            db.session.add(Product(name="Rice (1kg)", price=65, emoji="🍚"))
            db.session.add(Product(name="Apple", price=40, emoji="🍎"))
            db.session.add(Product(name="Biscuits", price=25, emoji="🍪"))
            db.session.add(Product(name="Water Bottle", price=20, emoji="💧"))
            db.session.commit()
    app.run(debug=True)

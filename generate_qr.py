import qrcode
import os
import sys

# Add the project root to path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app import app, db, Product

def generate_qr_codes(output_dir="qr_codes"):
    """Generate QR codes for all products in the database."""
    os.makedirs(output_dir, exist_ok=True)

    with app.app_context():
        products = Product.query.all()

        if not products:
            print("⚠️  No products found. Run app.py first to seed the database.")
            return

        print(f"Generating QR codes for {len(products)} products...\n")

        for product in products:
            img = qrcode.make(str(product.id))
            filename = f"{output_dir}/product_{product.id}_{product.name.replace(' ', '_')}.png"
            img.save(filename)
            print(f"  ✅ {product.name} (ID: {product.id}) → {filename}")

        print(f"\n✨ Done! QR codes saved to '{output_dir}/' folder.")
        print("Print these and stick them on products for scanning.")

if __name__ == '__main__':
    generate_qr_codes()

from flask import Flask, render_template, request, jsonify, send_file
import pandas as pd
import io
import os

import os

app = Flask(__name__)
app.config['MAX_CONTENT_LENGTH'] = 16 * 1024 * 1024
app.config['UPLOAD_FOLDER'] = 'uploads'
app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', 'dev-secret-key-change-in-production')

# Ensure uploads folder exists
os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)

from datetime import datetime, timedelta
from werkzeug.utils import secure_filename
import json

app = Flask(__name__)
app.config['MAX_CONTENT_LENGTH'] = 16 * 1024 * 1024  # 16MB max file size
app.config['UPLOAD_FOLDER'] = 'uploads'
app.config['SECRET_KEY'] = 'your-secret-key-change-in-production'

# Create uploads folder if it doesn't exist
os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)

ALLOWED_EXTENSIONS = {'csv', 'xlsx', 'xls'}

def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS

class TransactionMatcher:
    def __init__(self, tolerance_amount=10, tolerance_hours=24):
        self.tolerance_amount = tolerance_amount
        self.tolerance_hours = tolerance_hours
    
    def parse_mpesa_csv(self, file):
        """Parse M-Pesa statement CSV"""
        try:
            df = pd.read_csv(file)
            
            # Try to identify columns (flexible parsing)
            column_mappings = {
                'receipt': ['receipt_no', 'receipt', 'transaction_id', 'confirmation_code', 'receipt no'],
                'date': ['completion_time', 'transaction_date', 'date', 'transaction date', 'completion time'],
                'amount': ['paid_in', 'amount', 'paid in', 'transaction_amount'],
                'phone': ['other_party_info', 'phone', 'customer_phone', 'phone_number', 'other party info']
            }
            
            # Normalize column names
            df.columns = df.columns.str.strip().str.lower()
            
            # Map columns
            for key, possible_names in column_mappings.items():
                for col in df.columns:
                    if any(name.lower() in col.lower() for name in possible_names):
                        df[key] = df[col]
                        break
            
            # Clean and convert amount
            if 'amount' in df.columns:
                df['amount'] = df['amount'].astype(str).str.replace(',', '').str.replace('Ksh', '').str.strip()
                df['amount'] = pd.to_numeric(df['amount'], errors='coerce')
            
            # Parse date
            if 'date' in df.columns:
                df['transaction_date'] = pd.to_datetime(df['date'], errors='coerce')
            
            # Extract phone numbers (remove country code if present)
            if 'phone' in df.columns:
                df['phone'] = df['phone'].astype(str).str.extract(r'(\d{9,10})')[0]
            
            return df[['receipt', 'transaction_date', 'amount', 'phone']].dropna(subset=['amount'])
            
        except Exception as e:
            raise ValueError(f"Error parsing M-Pesa CSV: {str(e)}")
    
    def parse_sales_csv(self, file):
        """Parse sales records CSV"""
        try:
            df = pd.read_csv(file)
            
            column_mappings = {
                'sale_id': ['sale_id', 'invoice_no', 'invoice', 'sale id', 'invoice number'],
                'date': ['sale_date', 'date', 'transaction_date', 'sale date'],
                'amount': ['amount', 'total', 'total_amount', 'sale_amount', 'total amount'],
                'customer': ['customer_name', 'customer', 'client'],
                'phone': ['customer_phone', 'phone', 'contact', 'mobile']
            }
            
            # Normalize column names
            df.columns = df.columns.str.strip().str.lower()
            
            # Map columns
            for key, possible_names in column_mappings.items():
                for col in df.columns:
                    if any(name.lower() in col.lower() for name in possible_names):
                        df[key] = df[col]
                        break
            
            # Clean amount
            if 'amount' in df.columns:
                df['amount'] = df['amount'].astype(str).str.replace(',', '').str.replace('Ksh', '').str.strip()
                df['amount'] = pd.to_numeric(df['amount'], errors='coerce')
            
            # Parse date
            if 'date' in df.columns:
                df['sale_date'] = pd.to_datetime(df['date'], errors='coerce')
            
            # Extract phone numbers
            if 'phone' in df.columns:
                df['phone'] = df['phone'].astype(str).str.extract(r'(\d{9,10})')[0]
            
            return df[['sale_id', 'sale_date', 'amount', 'customer', 'phone']].dropna(subset=['amount'])
            
        except Exception as e:
            raise ValueError(f"Error parsing Sales CSV: {str(e)}")
    
    def match_transactions(self, mpesa_df, sales_df):
        """Match M-Pesa transactions to sales records"""
        matched = []
        unmatched_mpesa = []
        unmatched_sales = []
        
        sales_matched = set()
        
        for idx, mpesa_row in mpesa_df.iterrows():
            match_found = False
            best_match = None
            best_confidence = 0
            
            for sid, sale_row in sales_df.iterrows():
                if sid in sales_matched:
                    continue
                
                # Check amount match (within tolerance)
                amount_diff = abs(mpesa_row['amount'] - sale_row['amount'])
                
                # Check time proximity
                time_diff = None
                if pd.notna(mpesa_row.get('transaction_date')) and pd.notna(sale_row.get('sale_date')):
                    time_diff = abs((mpesa_row['transaction_date'] - 
                                   sale_row['sale_date']).total_seconds() / 3600)
                
                # Check phone number match
                phone_match = False
                if pd.notna(mpesa_row.get('phone')) and pd.notna(sale_row.get('phone')):
                    phone_match = str(mpesa_row['phone'])[-9:] == str(sale_row['phone'])[-9:]
                
                # Calculate confidence
                if amount_diff <= self.tolerance_amount:
                    confidence = self._calculate_confidence(amount_diff, time_diff, phone_match)
                    
                    if confidence > best_confidence:
                        best_confidence = confidence
                        best_match = {
                            'mpesa_receipt': str(mpesa_row['receipt']),
                            'mpesa_date': mpesa_row['transaction_date'].strftime('%Y-%m-%d %H:%M') if pd.notna(mpesa_row.get('transaction_date')) else 'N/A',
                            'mpesa_amount': float(mpesa_row['amount']),
                            'mpesa_phone': str(mpesa_row.get('phone', 'N/A')),
                            'sale_id': str(sale_row['sale_id']),
                            'sale_date': sale_row['sale_date'].strftime('%Y-%m-%d %H:%M') if pd.notna(sale_row.get('sale_date')) else 'N/A',
                            'sale_amount': float(sale_row['amount']),
                            'customer': str(sale_row.get('customer', 'N/A')),
                            'amount_diff': float(amount_diff),
                            'time_diff_hours': float(time_diff) if time_diff else None,
                            'phone_match': phone_match,
                            'confidence': confidence
                        }
                        
                        if confidence >= 80:  # Auto-match threshold
                            match_found = True
                            sales_matched.add(sid)
                            break
            
            if match_found and best_match:
                matched.append(best_match)
            elif best_match and best_confidence >= 60:  # Possible match
                best_match['status'] = 'possible'
                matched.append(best_match)
            else:
                unmatched_mpesa.append({
                    'receipt': str(mpesa_row['receipt']),
                    'date': mpesa_row['transaction_date'].strftime('%Y-%m-%d %H:%M') if pd.notna(mpesa_row.get('transaction_date')) else 'N/A',
                    'amount': float(mpesa_row['amount']),
                    'phone': str(mpesa_row.get('phone', 'N/A'))
                })
        
        # Find unmatched sales
        for sid, sale_row in sales_df.iterrows():
            if sid not in sales_matched:
                unmatched_sales.append({
                    'sale_id': str(sale_row['sale_id']),
                    'date': sale_row['sale_date'].strftime('%Y-%m-%d %H:%M') if pd.notna(sale_row.get('sale_date')) else 'N/A',
                    'amount': float(sale_row['amount']),
                    'customer': str(sale_row.get('customer', 'N/A'))
                })
        
        return matched, unmatched_mpesa, unmatched_sales
    
    def _calculate_confidence(self, amount_diff, time_diff, phone_match):
        """Calculate matching confidence score (0-100)"""
        score = 100
        
        # Amount matching (40 points)
        if amount_diff == 0:
            score += 0  # Perfect match
        elif amount_diff <= 1:
            score -= 5
        elif amount_diff <= 5:
            score -= 15
        else:
            score -= (amount_diff / self.tolerance_amount) * 40
        
        # Time matching (40 points)
        if time_diff is not None:
            if time_diff <= 1:
                score += 0  # Within 1 hour
            elif time_diff <= 6:
                score -= 10
            elif time_diff <= 12:
                score -= 20
            else:
                score -= (time_diff / self.tolerance_hours) * 40
        else:
            score -= 20  # No date info
        
        # Phone matching (20 points bonus)
        if phone_match:
            score = min(100, score + 20)
        
        return max(0, round(score, 2))

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/match', methods=['POST'])
def match_transactions():
    try:
        # Check if files are present
        if 'mpesa_file' not in request.files or 'sales_file' not in request.files:
            return jsonify({'error': 'Both M-Pesa and Sales CSV files are required'}), 400
        
        mpesa_file = request.files['mpesa_file']
        sales_file = request.files['sales_file']
        
        if mpesa_file.filename == '' or sales_file.filename == '':
            return jsonify({'error': 'No files selected'}), 400
        
        if not (allowed_file(mpesa_file.filename) and allowed_file(sales_file.filename)):
            return jsonify({'error': 'Only CSV, XLSX, and XLS files are allowed'}), 400
        
        # Get tolerance settings
        tolerance_amount = float(request.form.get('tolerance_amount', 10))
        tolerance_hours = float(request.form.get('tolerance_hours', 24))
        
        # Initialize matcher
        matcher = TransactionMatcher(tolerance_amount, tolerance_hours)
        
        # Parse files
        mpesa_df = matcher.parse_mpesa_csv(mpesa_file)
        sales_df = matcher.parse_sales_csv(sales_file)
        
        # Perform matching
        matched, unmatched_mpesa, unmatched_sales = matcher.match_transactions(mpesa_df, sales_df)
        
        # Calculate statistics
        stats = {
            'total_mpesa': len(mpesa_df),
            'total_sales': len(sales_df),
            'matched': len([m for m in matched if m.get('confidence', 0) >= 80]),
            'possible_matches': len([m for m in matched if m.get('confidence', 0) < 80]),
            'unmatched_mpesa': len(unmatched_mpesa),
            'unmatched_sales': len(unmatched_sales),
            'match_rate': round((len(matched) / len(sales_df) * 100), 2) if len(sales_df) > 0 else 0
        }
        
        return jsonify({
            'success': True,
            'stats': stats,
            'matched': matched,
            'unmatched_mpesa': unmatched_mpesa,
            'unmatched_sales': unmatched_sales
        })
        
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/export', methods=['POST'])
def export_results():
    try:
        data = request.json
        
        # Create Excel file with multiple sheets
        output = io.BytesIO()
        with pd.ExcelWriter(output, engine='openpyxl') as writer:
            # Matched transactions
            if data.get('matched'):
                matched_df = pd.DataFrame(data['matched'])
                matched_df.to_excel(writer, sheet_name='Matched', index=False)
            
            # Unmatched M-Pesa
            if data.get('unmatched_mpesa'):
                unmatched_mpesa_df = pd.DataFrame(data['unmatched_mpesa'])
                unmatched_mpesa_df.to_excel(writer, sheet_name='Unmatched M-Pesa', index=False)
            
            # Unmatched Sales
            if data.get('unmatched_sales'):
                unmatched_sales_df = pd.DataFrame(data['unmatched_sales'])
                unmatched_sales_df.to_excel(writer, sheet_name='Unmatched Sales', index=False)
        
        output.seek(0)
        
        return send_file(
            output,
            mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            as_attachment=True,
            download_name=f'matching_results_{datetime.now().strftime("%Y%m%d_%H%M%S")}.xlsx'
        )
        
    except Exception as e:
        return jsonify({'error': str(e)}), 500

if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    app.run(host='0.0.0.0', port=port, debug=False)

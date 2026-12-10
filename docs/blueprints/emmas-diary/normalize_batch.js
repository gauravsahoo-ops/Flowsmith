var MAX_TITLE = 255;
var MAX_DESC = 4000;
var MAX_FEATURES = 2000;
var MAX_URL = 2048;
var MAX_PAYLOAD_BYTES = 950000;
var MERCHANT_NAME = 'eBebek';
// false = send the clean destination URL from the affiliate "u=" parameter.
// true  = send the affiliate redirect URL exactly as supplied by Impact.
var USE_AFFILIATE_URL = false;

// Populate from Emma's Diary's published taxonomy before go-live.
// Exact keys must match the Impact CSV "Category" values.
var CATEGORY_MAP = {
  // 'Baby Bodysuits': ['Baby Clothing', 'Bodysuits'],
  // 'Baby Sleeping Bags & Sleepsuits': ['Baby Clothing', 'Sleepsuits'],
};

function clean(v) {
  return String(v === null || v === undefined ? '' : v)
    .replace(/[\u0000-\u0008\u000B\u000C\u000E-\u001F]/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();
}

function stripHtml(v) {
  return clean(String(v || '').replace(
    /<\s*\/?\s*(br|p|div|li|ul|ol|strong|b|em|i|span|h[1-6])\b[^>]*>/gi,
    ' '
  ));
}

function decodeEntities(v) {
  return String(v || '')
    .replace(/&amp;/g, '&')
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'")
    .replace(/&nbsp;/g, ' ');
}

function clip(v, n) {
  v = clean(v);
  return v.length > n ? v.slice(0, n) : v;
}

function clipWords(v, n) {
  v = clean(v);
  if (v.length <= n) return v;
  var cut = v.slice(0, n);
  var sp = cut.lastIndexOf(' ');
  if (sp > n * 0.8) cut = cut.slice(0, sp);
  return cut.replace(/[\s,;:.\-]+$/, '') + '...';
}

function price(v) {
  var s = clean(v).replace(/[^0-9.,\-]/g, '');
  if (!s) return { value: '', valid: true };
  if (s.indexOf(',') >= 0 && s.indexOf('.') >= 0) {
    s = s.replace(/,/g, '');
  } else if (s.indexOf(',') >= 0) {
    s = s.replace(',', '.');
  }
  var n = parseFloat(s);
  if (!isFinite(n) || n < 0) return { value: '', valid: false };
  return { value: n.toFixed(2), valid: true };
}

function validUrl(v) {
  var s = clean(v);
  if (s.length > MAX_URL) return '';
  if (!/^https?:\/\/[^\s]+$/i.test(s)) return '';
  return s;
}

function merchantUrl(v) {
  var s = clean(v);
  var m = s.match(/[?&]u=([^&]+)/);
  if (m) {
    try {
      var decoded = decodeURIComponent(m[1]);
      if (/^https?:\/\/[^\s]+$/i.test(decoded)) return decoded;
    } catch (e) {}
  }
  return s;
}

function stockFlag(v) {
  var s = clean(v).toUpperCase();
  if (s === 'Y' || s === 'YES' || s === '1' || s === 'TRUE' || s === 'IN STOCK') return 'Y';
  return 'N';
}

function fnv1a(str) {
  var h = 0x811c9dc5;
  for (var i = 0; i < str.length; i++) {
    h ^= str.charCodeAt(i);
    h = (h * 0x01000193) >>> 0;
  }
  return ('00000000' + h.toString(16)).slice(-8);
}

function utf8Bytes(str) {
  var n = 0;
  for (var i = 0; i < str.length; i++) {
    var c = str.charCodeAt(i);
    if (c < 128) n += 1;
    else if (c < 2048) n += 2;
    else if (c >= 0xD800 && c <= 0xDBFF) { n += 4; i++; }
    else n += 3;
  }
  return n;
}

var rows = ($json && $json.items) ? $json.items : [];
var RUN_ID = '{{ $execution.id }}';
var RUN_DATE = '{{ $now }}'.slice(0, 10);
var products = [];
var rejected = [];
var allSkus = [];
var rejectedCount = 0;
var outOfStock = 0;
var warnings = {
  description_truncated: 0,
  title_truncated: 0,
  image_missing: 0,
  rrp_missing: 0,
  rrp_below_sale: 0,
  category_unmapped: 0,
  affiliate_url: 0,
  zero_price: 0
};
var seen = {};

for (var i = 0; i < rows.length; i++) {
  var row = rows[i] || {};
  var sku = clean(row['Unique Merchant SKU']);
  var title = clean(row['Product Name']);
  if (sku) allSkus.push(sku);

  if (stockFlag(row['Stock Availability']) !== 'Y') {
    outOfStock++;
    continue;
  }
  if (!sku || !title) {
    rejectedCount++;
    if (rejected.length < 20) rejected.push({ sku: sku, reason: !sku ? 'missing_sku' : 'missing_title' });
    continue;
  }
  if (seen[sku]) {
    rejectedCount++;
    if (rejected.length < 20) rejected.push({ sku: sku, reason: 'duplicate_sku_in_batch' });
    continue;
  }

  var currency = clean(row['Currency']).toUpperCase();
  if (currency && currency !== 'GBP') {
    rejectedCount++;
    if (rejected.length < 20) rejected.push({ sku: sku, reason: 'non_gbp_currency:' + currency });
    continue;
  }

  var sale = price(row['Current Price']);
  var rrp = price(row['Original Price']);
  if (!sale.valid || sale.value === '') {
    rejectedCount++;
    if (rejected.length < 20) rejected.push({ sku: sku, reason: 'invalid_sale_price' });
    continue;
  }
  if (sale.value === '0.00') warnings.zero_price++;

  var merchant = validUrl(row['Product URL']);
  if (!merchant) {
    rejectedCount++;
    if (rejected.length < 20) rejected.push({ sku: sku, reason: 'invalid_product_url' });
    continue;
  }
  if (!USE_AFFILIATE_URL) {
    var direct = validUrl(merchantUrl(merchant));
    if (direct && direct !== merchant) {
      merchant = direct;
      warnings.affiliate_url++;
    }
  }

  var description = stripHtml(decodeEntities(row['Product Description']));
  if (description.length > MAX_DESC) {
    description = clipWords(description, MAX_DESC);
    warnings.description_truncated++;
  }
  if (!description) description = title;

  var featureParts = [];
  for (var b = 1; b <= 5; b++) {
    var bullet = clean(row['Product Bullet Point ' + b]);
    if (bullet) featureParts.push(bullet);
  }
  var color = clean(row['Color']);
  var material = clean(row['Material']);
  var size = clean(row['Size']);
  var sizeUnit = clean(row['Size Unit of Measure']);
  var age = clean(row['Age Range']);
  if (color) featureParts.push('Colour: ' + color);
  if (material) featureParts.push('Material: ' + material);
  if (size) featureParts.push('Size: ' + size + (sizeUnit ? ' ' + sizeUnit : ''));
  if (age) featureParts.push('Age: ' + age);
  var features = clip(featureParts.join(' | '), MAX_FEATURES);

  var category = clean(row['Category']);
  var mapped = CATEGORY_MAP[category];
  if (!mapped) warnings.category_unmapped++;
  var edCategory = mapped ? clean(mapped[0]) : '';
  var edSubCategory = mapped ? clean(mapped[1]) : '';

  var images = [];
  var mainImage = validUrl(row['Image URL']);
  if (mainImage) images.push(mainImage); else warnings.image_missing++;
  for (var a = 1; a <= 4; a++) {
    var alt = validUrl(row['Alternative Image URL ' + a]);
    if (alt) images.push(alt);
  }

  var rrpValue = rrp.value;
  if (!rrpValue) {
    warnings.rrp_missing++;
  } else if (parseFloat(rrpValue) < parseFloat(sale.value)) {
    rrpValue = '';
    warnings.rrp_below_sale++;
  }

  var titleValue = title;
  if (titleValue.length > MAX_TITLE) {
    titleValue = clip(titleValue, MAX_TITLE);
    warnings.title_truncated++;
  }

  products.push({
    ProductMerchantID: sku,
    BrandName: clean(row['Manufacturer']),
    EmmasDiaryCategory: edCategory,
    EmmasDiarySubCategory: edSubCategory,
    Title: titleValue,
    ProductDescription: description,
    Features: features,
    Dimensions: '',
    ExternalMerchantURL: merchant,
    ProductImageMerchantURL1: images.length > 0 ? images[0] : '',
    ProductImageMerchantURL2: images.length > 1 ? images[1] : '',
    ProductImageMerchantURL3: images.length > 2 ? images[2] : '',
    ProductImageMerchantURL4: images.length > 3 ? images[3] : '',
    ProductImageMerchantURL5: images.length > 4 ? images[4] : '',
    StockStatus: 'Y',
    RRP: rrpValue,
    SalePrice: sale.value,
    ProductMerchantName: MERCHANT_NAME,
    ProductOfferCode: null
  });

  seen[sku] = true;
}

allSkus.sort();

var payload = JSON.stringify({ products: { product: products } });
var payloadBytes = utf8Bytes(payload);
var sendable = products.length > 0 && payloadBytes <= MAX_PAYLOAD_BYTES;

return [{
  json: {
    batch_key: 'b' + fnv1a(allSkus.join('|')) + '-' + products.length,
    run_id: RUN_ID,
    run_date: RUN_DATE,
    eligible_count: products.length,
    out_of_stock_count: outOfStock,
    rejected_count: rejectedCount,
    source_rows: rows.length,
    payload: payload,
    payload_bytes: payloadBytes,
    sendable: sendable,
    skip_reason: products.length === 0 ? 'no_eligible_products' : (sendable ? '' : 'payload_too_large'),
    first_sku: products.length ? products[0].ProductMerchantID : '',
    last_sku: products.length ? products[products.length - 1].ProductMerchantID : '',
    category_unmapped: warnings.category_unmapped,
    warnings: warnings,
    rejected_samples: rejected
  }
}];

function hget(headers, name) {
  if (!headers) return '';
  var target = String(name).toLowerCase();
  for (var k in headers) {
    if (headers.hasOwnProperty(k) && String(k).toLowerCase() === target) {
      return headers[k];
    }
  }
  return '';
}

function parseBody(body) {
  if (body === null || body === undefined || body === '') {
    return { list: [], parse_error: false };
  }
  if (typeof body === 'string') {
    try {
      body = JSON.parse(body);
    } catch (e) {
      return { list: [], parse_error: true };
    }
  }
  if (body && body.length !== undefined && typeof body !== 'string') {
    return { list: body, parse_error: false };
  }
  return { list: [body], parse_error: false };
}

function statusOf(node) {
  if (!node) return '';
  return String(node.status || node.Status || node.statusCode || node.StatusCode || '');
}

var raw = $json || {};
var err = raw['$error'] || null;
var source = (err && raw.item) ? raw.item : raw;

if (raw.sendable === false) {
  return [{
    json: {
      batch_key: raw.batch_key || '',
      run_id: raw.run_id || '',
      run_date: raw.run_date || '',
      status: 'skipped',
      http_status: 0,
      product_count: 0,
      payload_bytes: Number(raw.payload_bytes || 0) || 0,
      first_sku: raw.first_sku || '',
      last_sku: raw.last_sku || '',
      response_statuses: '',
      response_parse_error: false,
      error_code: raw.skip_reason || 'SKIPPED',
      error_message: 'Batch skipped: ' + (raw.skip_reason || 'unknown')
    }
  }];
}

var headers = (raw.request && raw.request.headers) ? raw.request.headers : {};
var bodyParts = parseBody(raw.body !== undefined ? raw.body : (raw.response && raw.response.body));
var statuses = [];
for (var i = 0; i < bodyParts.list.length; i++) {
  var status = statusOf(bodyParts.list[i]);
  if (status) statuses.push(status);
}

var errDetails = (err && err.details) ? err.details : {};
var httpStatus = Number(raw.statusCode || raw.status || errDetails.statusCode || 0) || 0;
var httpOk = httpStatus >= 200 && httpStatus < 300;
var bodyOk = true;
for (var j = 0; j < statuses.length; j++) {
  if (statuses[j].charAt(0) !== '2') bodyOk = false;
}

var ok = !err && httpOk && bodyOk;
var errorCode = '';
var errorMessage = '';
if (err) {
  errorCode = String(err.code || 'HTTP_ERROR');
  errorMessage = String(err.message || '');
} else if (!bodyOk) {
  errorCode = 'PARTNER_STATUS';
  errorMessage = 'Partner returned non-2xx status: ' + statuses.join(',');
} else if (bodyParts.parse_error) {
  errorCode = 'RESPONSE_PARSE';
  errorMessage = 'Partner response was not valid JSON.';
}
if (errorMessage.length > 500) errorMessage = errorMessage.slice(0, 500);

var result = {
  batch_key: hget(headers, 'x-flowsmith-batch-key') || source.batch_key || '',
  run_id: hget(headers, 'x-flowsmith-run-id') || source.run_id || '',
  run_date: hget(headers, 'x-flowsmith-run-date') || source.run_date || '',
  status: ok ? 'success' : 'failed',
  http_status: httpStatus,
  product_count: Number(hget(headers, 'x-flowsmith-product-count') || source.eligible_count || 0) || 0,
  payload_bytes: Number(hget(headers, 'x-flowsmith-payload-bytes') || source.payload_bytes || 0) || 0,
  first_sku: hget(headers, 'x-flowsmith-first-sku') || source.first_sku || '',
  last_sku: hget(headers, 'x-flowsmith-last-sku') || source.last_sku || '',
  response_statuses: statuses.join(','),
  response_parse_error: bodyParts.parse_error,
  error_code: errorCode,
  error_message: errorMessage
};

return [{ json: result }];

var rows = ($json && $json.rows) ? $json.rows : [];
var total = rows.length;
var successCount = 0;
var failedCount = 0;
var skippedCount = 0;
var oversizeSkips = 0;
var productsSent = 0;
var productsProcessed = 0;
var failedKeys = [];
var skippedKeys = [];

for (var i = 0; i < rows.length; i++) {
  var row = rows[i] || {};
  var count = Number(row['product_count'] || 0) || 0;
  productsProcessed += count;
  if (row['status'] === 'success') {
    successCount++;
    productsSent += count;
  } else if (row['status'] === 'skipped') {
    skippedCount++;
    if (row['error_code'] === 'payload_too_large') oversizeSkips++;
    if (skippedKeys.length < 20) skippedKeys.push(row['batch_key'] || '');
  } else {
    failedCount++;
    if (failedKeys.length < 20) failedKeys.push(row['batch_key'] || '');
  }
}

var actionRequired = failedCount > 0 || oversizeSkips > 0;
var status = total === 0 ? 'empty' : (actionRequired ? 'partial' : 'success');
var runId = total > 0 ? (rows[0]['run_id'] || '') : '{{ $execution.id }}';
var runDate = total > 0 ? (rows[0]['run_date'] || '') : '{{ $now }}'.slice(0, 10);

var message = '';
if (failedCount > 0) {
  message = 'Emma\'s Diary sync partial failure: ' + failedCount + '/' + total +
    ' batches failed. Failed keys: ' + failedKeys.join(', ');
} else if (oversizeSkips > 0) {
  message = 'Emma\'s Diary sync blocked: ' + oversizeSkips +
    ' batches exceeded the payload guard. Lower the batch size. Keys: ' + skippedKeys.join(', ');
}

return [{
  json: {
    run_id: runId,
    run_date: runDate,
    finished_at: '{{ $now }}',
    total_batches: total,
    success_batches: successCount,
    failed_batches: failedCount,
    skipped_batches: skippedCount,
    oversize_skips: oversizeSkips,
    products_processed: productsProcessed,
    products_sent: productsSent,
    status: status,
    action_required: actionRequired,
    failed_keys: failedKeys.join(','),
    skipped_keys: skippedKeys.join(','),
    error_message: message
  }
}];

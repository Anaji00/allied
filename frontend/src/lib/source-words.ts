/** The server names where a prefilled value came from with a short code; say it in plain words. */
const WORDS: Record<string, string> = {
  this_purchase_order: 'this order',
  last_used: 'the last one used for them',
  vendor_list: 'the vendor list',
  customer_record: 'the customer’s record',
  last_order: 'their last order',
  last_sales_order: 'their last order',
  quote_sheet: 'the quote sheet',
  quote: 'the quote',
  job: 'the job',
  rfq: 'the quote request',
  another_request_of_this_customer: 'another request from this customer',
  unconfirmed_request_of_this_customer: 'another request from this customer',
};

/** A code may carry a note in brackets, such as another_request_of_this_customer (RFQ-2026-0017): the note is kept. */
export const sourceWords = (code?: string | null): string => {
  if (!code) return '';
  const m = /^([a-z_]+)\s*(\(.*\))?$/.exec(code.trim());
  if (!m) return code;
  return `${WORDS[m[1]] ?? m[1].replace(/_/g, ' ')}${m[2] ? ` ${m[2]}` : ''}`;
};

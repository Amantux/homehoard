# QR codes and scanning

Put a QR code on a box, scan it with your phone, and see what is inside without opening it.

> **The camera needs HTTPS.** If HomeHoard opens with `http://`, the browser blocks the camera. You can
> still enter a code by hand. See [Troubleshooting](Troubleshooting.md#the-camera-does-not-start).

## Print labels

1. Open an item, bin or location, select **QR codes** and create a code.
2. Open **Tools → Print QR stickers**.
3. Select the codes and the size of your label sheet:

   | Layout | Label size | In each row |
   |---|---|---|
   | Standard | 63.5 × 38.1 mm | 3 |
   | Small | 50.8 × 25.4 mm | 4 |
   | Large | 101.6 × 50.8 mm | 2 |

4. Select **Print**. Set the scale to 100%, not "Fit to page". Print on plain paper first and hold it
   against your label sheet.

![The label sheet](../screenshots/qr-codes.png)

> **Print after your address is final.** A code contains the address that you use when you print it. If that
> address changes later, the camera app of your phone opens the old one. The scanner inside HomeHoard still
> reads the code.

## Use codes that you already have

You can link a code that is already on the box: a QR sticker from a shop, or the product barcode (UPC or EAN).
Open the **QR codes** tab and add it, or scan an unknown code and link it. One item or bin can have many codes.

## Scan

Select 📷 in the top bar. The scanner can:

- open the item, bin or location
- check items out or in, one after another
- make a new bin from a code, and then fill it
- put items in a bin or location, one after another

To look up the name of an unknown product online, turn on `barcode_lookup` (add-on) or
`HBOX_BARCODE_LOOKUP` (Docker). It is off by default, because it sends the barcode to the internet.

## Move house with bins

1. Make a bin for each box and give it a code.
2. Scan the code, and add items while you pack.
3. At the new home, change the location of each bin. Its items move with it.
4. To find something, search for it. HomeHoard tells you which box it is in.

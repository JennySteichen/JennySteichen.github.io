// The photo upload page: shrink the photo before sending it, and say what is happening.
//
// A phone photo is several megabytes. Shrunk and in grey it is about a third of that, reads
// just as well, and takes far less of the server's memory. The server checks and shrinks
// every photo itself too, so if anything here fails the original is sent instead.

const MAX_SIDE = 3000; // the same as MAX_SIDE_PIXELS in photo_reader.py
const QUALITY = 0.9;
const MAX_BYTES = 15 * 1024 * 1024; // the same as MAX_PHOTO_BYTES in recipe_photo.py

async function shrink(file) {
  const photo = await createImageBitmap(file, { imageOrientation: "from-image" });
  const scale = Math.min(1, MAX_SIDE / Math.max(photo.width, photo.height));
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(photo.width * scale);
  canvas.height = Math.round(photo.height * scale);
  const context = canvas.getContext("2d", { willReadFrequently: true });
  context.fillStyle = "white"; // behind a see-through PNG
  context.fillRect(0, 0, canvas.width, canvas.height);
  context.drawImage(photo, 0, 0, canvas.width, canvas.height);
  photo.close();

  const pixels = context.getImageData(0, 0, canvas.width, canvas.height);
  const data = pixels.data;
  for (let i = 0; i < data.length; i += 4) {
    const grey = 0.299 * data[i] + 0.587 * data[i + 1] + 0.114 * data[i + 2];
    data[i] = data[i + 1] = data[i + 2] = grey;
  }
  context.putImageData(pixels, 0, 0);

  const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", QUALITY));
  canvas.width = canvas.height = 0; // phones are slow to give canvas memory back
  if (!blob) throw new Error("The photo could not be shrunk");
  return new File([blob], "photo.jpg", { type: "image/jpeg" });
}

const form = document.querySelector("[data-upload]");
const inputs = [...form.querySelectorAll("input[type=file]")]; // page 1, and page 2 if any
const button = form.querySelector("button[type=submit]");
const note = form.querySelector("[data-status]");
const noteText = note.textContent;
const buttonText = button.textContent;

function setBusy(busy) {
  button.disabled = busy;
  const many = inputs.filter((input) => input.files.length).length > 1;
  button.textContent = busy ? `Reading your photo${many ? "s" : ""}…` : buttonText;
  note.textContent = noteText;
  note.hidden = !busy;
}

async function sendSmaller(input) {
  try {
    const smaller = await shrink(input.files[0]);
    if (smaller.size < input.files[0].size) {
      const chosen = new DataTransfer();
      chosen.items.add(smaller);
      input.files = chosen.files;
    }
  } catch (error) {
    console.warn("Sending the original photo:", error);
  }
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (button.disabled || !inputs[0].files.length) return;
  setBusy(true);
  const chosen = inputs.filter((input) => input.files.length);
  for (const input of chosen) await sendSmaller(input); // one at a time, to spare the phone
  if (chosen.reduce((total, input) => total + input.files[0].size, 0) > MAX_BYTES) {
    setBusy(false);
    note.textContent = "That is too large to send (the limit is 15 MB). Try a smaller photo.";
    note.hidden = false;
    return;
  }
  form.submit();
});

// Coming back with the Back button shows the page as it was left: make it usable again.
window.addEventListener("pageshow", () => setBusy(false));

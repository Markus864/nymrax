# Camera glasses and phone camera companion (blueprint)

This is a design for a small companion app that sends what a camera sees to your Nymrax server and
gets back a spoken-length answer: "What does this label say?", "What is this part?", "Is the door
closed?". It is a blueprint, not a finished app. The server half (`POST /vision/ask`) is included in
Nymrax; the app half is a short piece of code per camera type, sketched below.

## What you get

```
camera (glasses or phone)
   |  JPEG frame, on demand or every few seconds
   v
companion app (Android shown, any platform works)
   |  HTTPS multipart POST /vision/ask   Authorization: Bearer <token>
   v
Nymrax server  --models.chat(question, images=[jpeg])-->  your chosen model
   |  {"answer": "..."}
   v
companion app: show the text and/or speak it (phone speaker or glasses audio)
```

## The endpoint

`POST /vision/ask`, `multipart/form-data`

| Field | Required | Notes |
|---|---|---|
| `image` | yes | One JPEG (PNG and WebP also accepted). Up to 8 MB. About 1024 px on the long side is plenty. |
| `question` | no | Plain text, up to 2000 characters. Default: "Describe what you see." |

Response `200`: `{"answer": "a red mug on a wooden desk"}`. In demo mode the answer is canned and
the response also has `"demo": true`.

Errors: `400` (no image, empty file, or not an image), `401` (token), `413` (over 8 MB),
`502` (the model provider failed; the message says why).

The route lives in `src/nymrax/router/vision_api.py`. To switch it on, add two lines to `create_app()`
in `src/nymrax/router/server.py`, just before `return app`:

```python
from . import vision_api
vision_api.register(app)
```

It uses the same bearer-token check as every other route. The model must support images (for
example a Claude, GPT-4-class, Gemini, or a local vision model such as one of the llava or qwen-vl
families through Ollama). Pick it in `config.yaml` under `model:`. If the configured model cannot
read images the server returns a `502` with the provider's message.

Try it without any app:

```bash
curl -X POST http://127.0.0.1:9101/vision/ask \
  -H "Authorization: Bearer $NYMRAX_API_TOKEN" \
  -F image=@photo.jpg -F "question=What is in this picture?"
```

## Getting frames from the camera

Pick the source that fits your hardware. The server does not care where the JPEG came from.

1. **The phone's own camera.** The simplest and most reliable. Use CameraX on Android
   (`ImageCapture` for a still, `ImageAnalysis` for a stream) or AVFoundation on iOS. Wear the
   phone in a chest mount or hold it up. Start here to prove the loop works.
2. **Smart glasses with a vendor SDK.** Several camera glasses publish a developer kit that hands
   your app a photo or a video stream over Bluetooth or Wi-Fi. The shape is nearly always the
   same: connect to the glasses, ask for a photo (or subscribe to preview frames), receive bytes,
   convert to JPEG. Check the maker's developer site for current availability, supported
   models and terms, because these programs change and some are limited to approved partners.
   Features to look for: "photo capture", "camera stream" or "preview frames", and a way to play
   audio back to the glasses.
3. **Glasses or cameras that expose a network stream.** Some devices serve an RTSP, HLS or MJPEG stream
   on your own network or a hotspot. Grab one frame with MediaMetadataRetriever, FFmpeg, or an
   `MJPEG` reader, and send that.
4. **Glasses that only record to their own app.** If there is no SDK, the practical route is
   to share a photo from the glasses' app into your companion app through the Android share sheet
   (an `ACTION_SEND` intent filter for `image/*`). It is manual, but it needs no SDK.

Do not use unofficial or reverse-engineered protocols for a device you do not own, and respect
the maker's terms.

## Data flow and costs

- **On demand beats continuous.** Send a frame when the wearer asks (button, tap, or a wake word
  handled by the glasses or phone). A continuous stream means one model call every few seconds, which
  adds up quickly. If you want "watch for X", send one frame every 5 to 10 seconds and cap it in the app.
- **Shrink before sending.** Resize to about 1024 px and compress to JPEG quality 70 to 80. That is usually
  100 to 300 KB and answers just as well.
- **Spend limits apply.** The call goes through `models.chat`, so the daily spend cap in `config.yaml` covers it.
- **Latency.** Expect 1 to 5 seconds on a hosted model, longer on a small local model. Show "thinking" in the
  app, and keep answers short (the endpoint asks the model to be brief).

## Privacy

A camera that goes where you go sees other people. Design for that:

- **Nothing is stored by default.** The server holds the image in memory for the request and does not
  write it to disk. Keep it that way unless you choose otherwise.
- **The frame goes to your model provider.** With a hosted model the picture leaves your server. Use a local
  vision model if that matters.
- **Always send over HTTPS or a private VPN** (see `apps/phone/README.md`, "Reaching your server safely").
  Never send frames over plain http across the internet. Keep the token in secure storage, not in code.
- **Tell people.** Show a clear "camera on" indicator, send only when the wearer asks, and do not record
  other people without them knowing. Follow your local laws on recording in private places, workplaces
  and shops.
- **Do not log images.** Log the question and the time, not the picture or the answer, if the scene may be private.
- **Avoid identifying people.** The endpoint is for objects, text and scenes. Do not build face recognition on it.

## Minimal Android sketch (Kotlin)

This is pseudo-implementation to show the shape. It assumes you already have a `Bitmap` or a JPEG
`ByteArray` from your camera source, and the server address and token from secure storage.

```kotlin
import okhttp3.*
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONObject
import java.io.ByteArrayOutputStream

class NymraxVision(private val baseUrl: String, private val token: String) {
    private val http = OkHttpClient.Builder()
        .callTimeout(java.time.Duration.ofSeconds(60))
        .build()

    /** Shrink a bitmap to ~1024 px and return JPEG bytes. */
    fun toJpeg(src: android.graphics.Bitmap, maxSide: Int = 1024, quality: Int = 80): ByteArray {
        val scale = maxSide.toFloat() / maxOf(src.width, src.height)
        val bmp = if (scale < 1f)
            android.graphics.Bitmap.createScaledBitmap(src, (src.width * scale).toInt(), (src.height * scale).toInt(), true)
        else src
        return ByteArrayOutputStream().also { bmp.compress(android.graphics.Bitmap.CompressFormat.JPEG, quality, it) }.toByteArray()
    }

    /** Blocking call: run it off the main thread (a coroutine on Dispatchers.IO). */
    fun ask(jpeg: ByteArray, question: String): String {
        val body = MultipartBody.Builder().setType(MultipartBody.FORM)
            .addFormDataPart("question", question)
            .addFormDataPart("image", "frame.jpg", jpeg.toRequestBody("image/jpeg".toMediaType()))
            .build()
        val request = Request.Builder()
            .url("$baseUrl/vision/ask")
            .header("Authorization", "Bearer $token")
            .post(body)
            .build()
        http.newCall(request).execute().use { response ->
            val text = response.body?.string().orEmpty()
            if (!response.isSuccessful) {
                val msg = runCatching { JSONObject(text).optString("error") }.getOrDefault("")
                error(msg.ifBlank { "HTTP ${response.code}" })
            }
            return JSONObject(text).getString("answer")
        }
    }
}

// Glue: one tap (or a glasses button) = one answer.
//
// glasses.onPhoto { jpeg ->                        // vendor SDK callback, or CameraX ImageCapture
//     scope.launch(Dispatchers.IO) {
//         val answer = vision.ask(jpeg, "What does this say?")
//         withContext(Dispatchers.Main) {
//             textView.text = answer
//             tts.speak(answer, TextToSpeech.QUEUE_FLUSH, null, "answer")   // or send audio to the glasses
//         }
//     }
// }
```

Gradle: `implementation("com.squareup.okhttp3:okhttp:4.12.0")`. Add the `INTERNET` permission, and
`CAMERA` if you capture with the phone. Use `EncryptedSharedPreferences` (or the Android Keystore) for the token.

Voice in, answer out: combine this with `SpeechRecognizer` for the question and `TextToSpeech` for the
reply. That gives you "look at this, what is it?" hands-free. For a face-to-face voice chat
rather than one-shot questions, use the avatar flow described in `apps/phone/README.md`.

## Suggested build order

1. Prove the server route with `curl` and a photo.
2. Build the phone-camera version: one button, one frame, one spoken answer.
3. Add the share-sheet intake, so photos from any camera app can be sent.
4. Add a vendor glasses SDK as just another frame source, if you have such glasses.
5. Add optional extras: a question history, "ask again about the same frame", or a "describe every 10
   seconds" mode with a hard cap.

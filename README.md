# photo-frame

Local service for the family Samsung Frame. Phones upload the original photo to a Mac mini on the tailnet. The mini keeps that file, renders a 4K captioned JPEG, and Home Assistant pulls the renders onto the TV.

Setup is in [docs/SETUP.md](docs/SETUP.md).

Caption text uses the [Outfit](https://github.com/Outfitio/Outfit-Fonts) font, licensed under the SIL Open Font License. See `photo_frame/fonts/OFL.txt`.

Face-aware 16:9 crops use the YuNet model from [OpenCV Zoo](https://github.com/opencv/opencv_zoo), MIT licensed. See `photo_frame/models/LICENSE`.

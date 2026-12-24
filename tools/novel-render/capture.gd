extends SceneTree

func _initialize() -> void:
    _capture.call_deferred()

func _fail(reason: String) -> void:
    printerr("SMOKE_ERROR ", reason)
    quit(1)

func _capture() -> void:
    var args := OS.get_cmdline_user_args()
    if args.size() != 4 or args[0] != "--scene" or args[2] != "--output":
        _fail("expected --scene res://... --output ABS_NEW.png")
        return
    var scene := args[1]
    var out := args[3]
    if not scene.begins_with("res://") or ".." in scene.split("/") or not scene.ends_with(".tscn"):
        _fail("expected a project-local .tscn")
        return
    if not out.is_absolute_path() or "://" in out or not out.ends_with(".png") or FileAccess.file_exists(out):
        _fail("expected a fresh absolute PNG path")
        return
    var display := DisplayServer.get_name()
    if display.to_lower() not in ["x11", "wayland"]:
        _fail("real Linux display required")
        return
    var err := change_scene_to_file(scene)
    if err != OK:
        _fail(error_string(err))
        return
    await scene_changed
    for i in range(3):
        await RenderingServer.frame_post_draw
    if root.get_camera_3d() == null:
        _fail("no active root Camera3D")
        return
    var image := root.get_texture().get_image()
    if image == null or image.is_empty():
        _fail("empty viewport")
        return
    if image.get_format() not in [Image.FORMAT_RGB8, Image.FORMAT_RGBA8]:
        image.convert(Image.FORMAT_RGBA8)
    err = image.save_png(out)
    if err != OK:
        _fail(error_string(err))
        return
    print("NOVEL_RENDER_CAPTURE ", JSON.stringify({
        "engine": Engine.get_version_info()["string"],
        "display": display,
        "renderer": RenderingServer.get_current_rendering_method(),
        "driver": RenderingServer.get_current_rendering_driver_name(),
        "adapter": RenderingServer.get_video_adapter_name(),
        "width": image.get_width(), "height": image.get_height()
    }))
    quit(0)

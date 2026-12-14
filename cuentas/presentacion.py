def nombre_persona(usuario):
    return usuario.get_full_name() or usuario.email or usuario.get_username()

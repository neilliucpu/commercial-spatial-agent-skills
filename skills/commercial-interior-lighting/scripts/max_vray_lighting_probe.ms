/*
  Candidate read-only MAXScript probe. Loading this file defines a function only.
  Explicit use inside 3ds Max: CRL_ReadOnlyLightingProbe()
  No constructors, setters, selection changes, save, render, or file writes.
  Executed read-only in isolated Max 2027 / V-Ray 7.40.02 on 2026-11-14.
  A reported property is not proof of its enum semantics or rendering behavior.
*/

fn CRL_ReadOnlyLightingProbe =
(
    local report = stringStream ""

    fn writeProps obj props stream =
    (
        for prop in props do
        (
            if isProperty obj prop then
            (
                try (format "  % = %\n" prop (getProperty obj prop) to:stream)
                catch (format "  % = READ_ERROR: %\n" prop (getCurrentException()) to:stream)
            )
            else format "  % = PROPERTY_UNAVAILABLE\n" prop to:stream
        )
    )

    format "COMMERCIAL LIGHTING READ-ONLY PROBE\n" to:report
    format "Host version: %\n" (maxVersion()) to:report
    try (format "V-Ray version: %\n" (vrayVersion()) to:report)
    catch (format "V-Ray version: UNAVAILABLE: %\n" (getCurrentException()) to:report)
    try (format "Renderer: %\n" (classOf renderers.current) to:report)
    catch (format "Renderer: READ_ERROR: %\n" (getCurrentException()) to:report)
    format "Scene: %\n" (maxFilePath + maxFileName) to:report
    try (format "System units: % scale %; display %\n" units.SystemType units.SystemScale units.DisplayType to:report)
    catch (format "Units: READ_ERROR: %\n" (getCurrentException()) to:report)

    local lightClass = try (VRayLight) catch (undefined)
    local sunClass = try (VRaySun) catch (undefined)
    local bitmapClass = try (VRayBitmap) catch (undefined)
    format "Class VRayLight: %\n" lightClass to:report
    format "Class VRaySun: %\n" sunClass to:report
    format "Class VRayBitmap: %\n" bitmapClass to:report
    format "No instances are constructed to inspect missing classes/properties.\n" to:report

    for node in lights do
    (
        format "\nLIGHT % | class % | handle %\n" node.name (classOf node) (getHandleByAnim node) to:report
        writeProps node #(#on, #enabled, #type, #units, #normalizeColor, #multiplier,
            #intensity_multiplier, #size_multiplier, #size0, #size1, #sizeLength,
            #sizeWidth, #invisible, #castShadows, #noDecay, #lightDistribution,
            #affect_diffuse, #affect_specular, #affect_reflections,
            #dome_adaptive, #texmap, #texmap_on, #texmap_locktodome,
            #skylightPortal, #targeted, #target, #transform,
            #excludeList, #includeList, #inclExclType) report
    )

    if bitmapClass != undefined then
    (
        local maps = try (getClassInstances bitmapClass) catch (undefined)
        if maps == undefined then
            format "\nVRayBitmap enumeration: UNAVAILABLE\n" to:report
        else
        (
            format "\nExisting VRayBitmap instances: %\n" maps.count to:report
            for tex in maps do
            (
                format "\nMAP % | class %\n" tex.name (classOf tex) to:report
                writeProps tex #(#HDRIMapName, #maptype, #horizontalRotation,
                    #verticalRotation, #multiplier, #renderMultiplier,
                    #color_space, #rgbColorSpace, #gamma) report
            )
        )
    )

    local resultText = report as string
    close report
    format "%\n" resultText
    resultText
)
